"""Daily puzzle game results, players and NYT stats snapshots.

Everything lives in the activity table, following the cube-solve pattern:

- ``game_result``: pk ``ACTIVITY#GAME#<game>``, sk
  ``DATE#<puzzle_date>#PLAYER#<player>``. The key is the idempotency check, so
  re-sending a result hits the same item.
- ``game_player``: pk ``ACTIVITY#GAME_PLAYER``, sk ``PLAYER#<slug>``
- ``game_snapshot``: pk ``ACTIVITY#GAME_SNAPSHOT#<source>``, sk ``DATE#<date>``

A result keeps every source it has been sent from (``sources``), and is parsed
from the richest one (``best_source``). Re-sending a source the result already
has is a no-op: the first copy wins.

Every result write is conditional on the item being as it was read (absent,
or at the same ``revision``, which each write increments), so overlapping
imports and re-parses can't overwrite each other: the loser re-reads and
merges again.
"""

import os
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from common.activity_table import iso_now
from common.dynamo import query_all
from common.games_parse import (
    GAMES,
    PARSER_VERSION,
    SOURCE_RANK,
    GameParseError,
    is_iso_date,
    parse,
    slim_source,
)

_TABLE = boto3.resource("dynamodb").Table(os.environ["ACTIVITY_TABLE"])

DEFAULT_PLAYER = "ben"
WRITE_ATTEMPTS = 3
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class WriteConflict(Exception):
    """A result kept changing underneath us for every attempt."""


def result_pk(game: str) -> str:
    return f"ACTIVITY#GAME#{game}"


def result_sk(puzzle_date: str, player: str) -> str:
    return f"DATE#{puzzle_date}#PLAYER#{player}"


def player_pk() -> str:
    return "ACTIVITY#GAME_PLAYER"


def snapshot_pk(source: str) -> str:
    return f"ACTIVITY#GAME_SNAPSHOT#{source}"


def is_player_slug(value: object) -> bool:
    return isinstance(value, str) and bool(_SLUG.match(value))


def _nearest_month_day(near: str, month: int, day: int) -> str | None:
    """The date with this month and day closest to `near`, so a Dec 31 share
    logged on Jan 1 stays in the old year."""
    anchor = date.fromisoformat(near)
    candidates = []
    for year in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            candidates.append(date(year, month, day))
        except ValueError:  # Feb 29 in a non-leap year
            continue
    if not candidates:
        return None
    return min(candidates, key=lambda d: abs(d - anchor)).isoformat()


def prepare_record(record: object) -> dict:
    """Validate and parse one incoming result.

    A record has ``game``, ``source`` and ``raw``, plus optional ``player``
    (default ``ben``), ``puzzle_date`` and ``played_at``. ``puzzle_date`` is
    required only for games whose puzzle number doesn't pin down the date.
    When both are known and disagree, the number wins and a warning says so,
    since share text is often logged a day or two late.

    Returns the normalized record with its ``parsed`` result. Raises
    GameParseError with a message fit for the caller.
    """
    if not isinstance(record, dict):
        raise GameParseError("record must be an object")

    game = record.get("game")
    if not isinstance(game, str) or game not in GAMES:
        raise GameParseError(f"game must be one of {GAMES}")

    source = record.get("source")
    if not isinstance(source, str) or source not in SOURCE_RANK:
        raise GameParseError(f"source must be one of {tuple(SOURCE_RANK)}")

    player = record.get("player", DEFAULT_PLAYER)
    if not is_player_slug(player):
        raise GameParseError("player must be a lowercase slug")

    supplied_date = record.get("puzzle_date")
    if supplied_date is not None and not is_iso_date(supplied_date):
        raise GameParseError("puzzle_date must be a YYYY-MM-DD date")

    played_at = record.get("played_at")
    if played_at is not None and not isinstance(played_at, str):
        raise GameParseError("played_at must be an ISO 8601 string")

    parsed = parse(game, source, record.get("raw"))
    if parsed.get("month_day") and supplied_date:
        parsed["puzzle_date"] = _nearest_month_day(supplied_date, *parsed["month_day"])
    puzzle_date = parsed["puzzle_date"] or supplied_date
    if puzzle_date is None:
        raise GameParseError(f"puzzle_date is required for {game}")
    if supplied_date and parsed["puzzle_date"] and supplied_date != parsed["puzzle_date"]:
        parsed["warnings"].append(
            f"puzzle_date {supplied_date} ignored: puzzle {parsed['puzzle']} "
            f"is {parsed['puzzle_date']}"
        )

    return {
        "game": game,
        "source": source,
        "raw": slim_source(game, source, record.get("raw")),
        "player": player,
        "puzzle_date": puzzle_date,
        "played_at": parsed["played_at"] or played_at,
        "parsed": parsed,
    }


def best_source(sources: dict) -> str:
    return max(sources, key=lambda source: SOURCE_RANK[source])


def make_result_item(
    game: str,
    player: str,
    puzzle_date: str,
    sources: dict,
    played_at: str | None,
    created_at: str,
    updated_at: str,
    parsed: dict | None = None,
    parser_version: int = PARSER_VERSION,
    revision: int = 1,
) -> dict:
    """The full item for a result, parsed from its best source.

    Pass `parsed` when it's already been parsed from that source, to skip
    parsing it again. When `parsed` is an older stored parse being kept, pass
    its `parser_version` too, so the item is still re-parsed later.
    """
    best = best_source(sources)
    if parsed is None:
        parsed = parse(game, best, from_dynamo(sources[best]))
        parser_version = PARSER_VERSION
    played_at = parsed.get("played_at") or played_at

    item = {
        "pk": result_pk(game),
        "sk": result_sk(puzzle_date, player),
        "entity_type": "game_result",
        "game": game,
        "puzzle": parsed["puzzle"],
        "puzzle_date": puzzle_date,
        "player": player,
        "sources": sources,
        "best_source": best,
        "parsed": parsed,
        "parser_version": parser_version,
        "created_at": created_at,
        "updated_at": updated_at,
        "revision": revision,
    }
    if played_at:
        item["played_at"] = played_at
    return to_dynamo(item)


def merge_records(current: dict | None, records: list[dict], now: str) -> tuple[dict | None, list[str]]:
    """Fold prepared records for one key into the stored item (or None).

    Returns the item to write (None when nothing changed) and one status per
    record: created, upgraded or unchanged.
    """
    item, statuses, changed = current, [], False
    for record in records:
        if item is None:
            item = make_result_item(
                game=record["game"],
                player=record["player"],
                puzzle_date=record["puzzle_date"],
                sources={record["source"]: record["raw"]},
                played_at=record["played_at"],
                created_at=now,
                updated_at=now,
                parsed=record["parsed"],
            )
            statuses.append("created")
            changed = True
            continue

        if record["source"] in item["sources"]:
            statuses.append("unchanged")
            continue

        sources = {**item["sources"], record["source"]: record["raw"]}
        upgraded = best_source(sources) != item["best_source"]
        item = make_result_item(
            game=record["game"],
            player=record["player"],
            puzzle_date=record["puzzle_date"],
            sources=sources,
            played_at=item.get("played_at") or record["played_at"],
            created_at=item.get("created_at", now),
            updated_at=now,
            parsed=record["parsed"] if upgraded else item.get("parsed"),
            parser_version=(
                PARSER_VERSION if upgraded else int(item.get("parser_version", 0))
            ),
            revision=_next_revision(current),
        )
        statuses.append("upgraded" if upgraded else "unchanged")
        changed = True

    return (item if changed else None), statuses


def put_results_batch(records: list[dict]) -> dict:
    """Write many prepared results at once (see prepare_record).

    Returns ``{"created": n, "upgraded": n, "unchanged": n, "results": [...]}``
    with one ``{game, puzzle, puzzle_date, player, status}`` per record, in
    order. A result is ``upgraded`` when the new source outranks every source
    it had, which re-parses it from that source. A lower-ranked new source is
    still kept in ``sources``, but the result itself is ``unchanged``.

    Like put_solves_batch, records are grouped by game, and each group costs
    one range Query over the dates it spans. Records for one key are merged in
    order, then written with one conditional PutItem; if the item changed
    since the Query, it's re-read and merged again.
    """
    by_key: dict[tuple[str, str], list[tuple[int, dict]]] = defaultdict(list)
    for index, record in enumerate(records):
        sk = result_sk(record["puzzle_date"], record["player"])
        by_key[(record["game"], sk)].append((index, record))

    stored: dict[tuple[str, str], dict] = {}
    by_game: dict[str, list[str]] = defaultdict(list)
    for game, sk in by_key:
        by_game[game].append(sk)
    for game, sks in by_game.items():
        dates = [sk.split("#")[1] for sk in sks]
        for item in _existing_results(game, min(dates), max(dates)):
            stored[(game, item["sk"])] = item

    now = iso_now()
    statuses: list[dict | None] = [None] * len(records)
    for key, keyed in by_key.items():
        current = stored.get(key)
        for attempt in range(WRITE_ATTEMPTS):
            item, key_statuses = merge_records(current, [r for _, r in keyed], now)
            if item is None or _put_if_unchanged(item, current):
                break
            current = _get_result(*key)
        else:
            raise WriteConflict(f"{key[0]} {key[1]} kept changing; try again")

        result = item or current
        for (index, record), status in zip(keyed, key_statuses):
            statuses[index] = {
                "game": record["game"],
                "puzzle": result.get("puzzle"),
                "puzzle_date": record["puzzle_date"],
                "player": record["player"],
                "status": status,
            }

    counts = {"created": 0, "upgraded": 0, "unchanged": 0}
    for status in statuses:
        counts[status["status"]] += 1
    return {**counts, "results": statuses}


def _put_if_unchanged(item: dict, current: dict | None) -> bool:
    """Write `item` only if the stored copy is still `current`."""
    if current is None:
        condition = Attr("pk").not_exists()
    elif "revision" in current:
        condition = Attr("revision").eq(current["revision"])
    else:
        condition = Attr("revision").not_exists() & Attr("updated_at").eq(current["updated_at"])
    try:
        _TABLE.put_item(Item=item, ConditionExpression=condition)
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def _next_revision(current: dict | None) -> int:
    return int((current or {}).get("revision", 0)) + 1


def _revision_condition(item: dict, name: str) -> dict:
    """A low-level condition that `item` is still at its stored revision."""
    if "revision" in item:
        return {
            "ConditionExpression": f"revision = :{name}",
            "ExpressionAttributeValues": {f":{name}": item["revision"]},
        }
    return {"ConditionExpression": "attribute_not_exists(revision)"}


def _get_result(game: str, sk: str) -> dict | None:
    return _TABLE.get_item(Key={"pk": result_pk(game), "sk": sk}, ConsistentRead=True).get("Item")


def _existing_results(game: str, date_from: str, date_to: str) -> list[dict]:
    """Every stored result for `game` between two puzzle dates, all players."""
    return query_all(
        _TABLE,
        KeyConditionExpression=Key("pk").eq(result_pk(game))
        & Key("sk").between(f"DATE#{date_from}#", f"DATE#{date_to}#~"),
        ConsistentRead=True,
    )


def list_results(
    game: str | None = None,
    player: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict]:
    """Results for one game (or every game), optionally for one player and
    within an inclusive puzzle date range. Either end of the range can be
    left open, and a reversed range matches nothing. Sorted by game, then
    date."""
    if date_from and date_to and date_from > date_to:
        return []
    lower = f"DATE#{date_from}#" if date_from else None
    upper = f"DATE#{date_to}#~" if date_to else None

    items: list[dict] = []
    for g in (game,) if game else GAMES:
        key_cond = Key("pk").eq(result_pk(g))
        if lower and upper:
            key_cond &= Key("sk").between(lower, upper)
        elif lower:
            key_cond &= Key("sk").gte(lower)
        elif upper:
            key_cond &= Key("sk").lte(upper)
        items.extend(query_all(_TABLE, KeyConditionExpression=key_cond))

    if player:
        items = [item for item in items if item.get("player") == player]
    return items


def reparse_stale_results(game: str | None = None) -> int:
    """Re-parse every result stored with an older PARSER_VERSION.

    If the new parse dates the puzzle differently (say, after an epoch fix),
    the result moves to its new key, merging with anything already there, in
    one transaction. Results whose best source no longer parses keep their
    old parse, so one bad parser change can't wipe history, and results that
    change mid-reparse are left for the next run. Returns how many were
    rewritten.
    """
    now = iso_now()
    rewritten = 0
    for item in list_results(game=game):
        if int(item.get("parser_version", 0)) >= PARSER_VERSION:
            continue
        try:
            sources = item["sources"]
            best = best_source(sources)
            parsed = parse(item["game"], best, from_dynamo(sources[best]))
        except GameParseError:
            continue

        puzzle_date = parsed["puzzle_date"] or item["puzzle_date"]
        if puzzle_date == item["puzzle_date"]:
            new_item = make_result_item(
                game=item["game"],
                player=item["player"],
                puzzle_date=puzzle_date,
                sources=sources,
                played_at=item.get("played_at"),
                created_at=item.get("created_at", now),
                updated_at=now,
                parsed=parsed,
                revision=_next_revision(item),
            )
            rewritten += _put_if_unchanged(new_item, item)
        else:
            rewritten += _move_result(item, puzzle_date, parsed, now)
    return rewritten


def _move_result(item: dict, puzzle_date: str, parsed: dict, now: str) -> bool:
    """Move a result to the key for its corrected puzzle date."""
    new_sk = result_sk(puzzle_date, item["player"])
    there = _get_result(item["game"], new_sk)
    sources = {**(there or {}).get("sources", {}), **item["sources"]}
    best = best_source(sources)
    if best != item["best_source"]:
        parsed = parse(item["game"], best, from_dynamo(sources[best]))

    moved = make_result_item(
        game=item["game"],
        player=item["player"],
        puzzle_date=puzzle_date,
        sources=sources,
        played_at=item.get("played_at") or (there or {}).get("played_at"),
        created_at=min(item.get("created_at", now), (there or {}).get("created_at", now)),
        updated_at=now,
        parsed=parsed,
        revision=_next_revision(there),
    )
    # The resource's client takes plain Python values and serializes them.
    put = {"TableName": _TABLE.name, "Item": moved}
    if there is None:
        put |= {"ConditionExpression": "attribute_not_exists(pk)"}
    else:
        put |= _revision_condition(there, "there")
    try:
        _TABLE.meta.client.transact_write_items(
            TransactItems=[
                {"Put": put},
                {
                    "Delete": {
                        "TableName": _TABLE.name,
                        "Key": {"pk": item["pk"], "sk": item["sk"]},
                        **_revision_condition(item, "old"),
                    }
                },
            ]
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "TransactionCanceledException":
            return False
        raise
    return True


# --- Players ----------------------------------------------------------------


def put_player(slug: str, display_name: str) -> dict:
    if not is_player_slug(slug):
        raise ValueError("player must be a lowercase slug")

    now = iso_now()
    sk = f"PLAYER#{slug}"
    existing = _TABLE.get_item(Key={"pk": player_pk(), "sk": sk}).get("Item") or {}
    item = {
        "pk": player_pk(),
        "sk": sk,
        "entity_type": "game_player",
        "player": slug,
        "display_name": display_name,
        "created_at": existing.get("created_at", now),
        "updated_at": now,
    }
    _TABLE.put_item(Item=item)
    return item


def list_players() -> list[dict]:
    return query_all(_TABLE, KeyConditionExpression=Key("pk").eq(player_pk()))


# --- Snapshots --------------------------------------------------------------


def put_snapshot(snapshot_date: str, stats: dict, source: str = "nyt") -> dict:
    """Store a lifetime stats block (e.g. NYT's ``player.stats``) as-is."""
    if not is_iso_date(snapshot_date):
        raise ValueError("snapshot_date must be a YYYY-MM-DD date")
    item = to_dynamo(
        {
            "pk": snapshot_pk(source),
            "sk": f"DATE#{snapshot_date}",
            "entity_type": "game_snapshot",
            "source": source,
            "snapshot_date": snapshot_date,
            "stats": stats,
            "created_at": iso_now(),
        }
    )
    _TABLE.put_item(Item=item)
    return item


def list_snapshots(source: str = "nyt") -> list[dict]:
    return query_all(_TABLE, KeyConditionExpression=Key("pk").eq(snapshot_pk(source)))


# --- DynamoDB types ---------------------------------------------------------


def to_dynamo(value):
    """Convert floats to Decimal (DynamoDB rejects floats), recursively."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: to_dynamo(v) for key, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_dynamo(v) for v in value]
    return value


def from_dynamo(value):
    """Convert Decimals back to int or float, recursively, so stored raw
    payloads parse the same way they did when they arrived."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: from_dynamo(v) for key, v in value.items()}
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    return value
