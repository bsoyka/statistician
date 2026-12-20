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
"""

import os
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

from common.activity_table import iso_now
from common.dynamo import query_all
from common.games_parse import (
    GAMES,
    PARSER_VERSION,
    SOURCE_RANK,
    GameParseError,
    parse,
    slim_source,
)

_TABLE = boto3.resource("dynamodb").Table(os.environ["ACTIVITY_TABLE"])

DEFAULT_PLAYER = "ben"
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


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
    if game not in GAMES:
        raise GameParseError(f"game must be one of {GAMES}")

    source = record.get("source")
    if source not in SOURCE_RANK:
        raise GameParseError(f"source must be one of {tuple(SOURCE_RANK)}")

    player = record.get("player", DEFAULT_PLAYER)
    if not is_player_slug(player):
        raise GameParseError("player must be a lowercase slug")

    supplied_date = record.get("puzzle_date")
    if supplied_date is not None and not _is_date(supplied_date):
        raise GameParseError("puzzle_date must be a YYYY-MM-DD date")

    played_at = record.get("played_at")
    if played_at is not None and not isinstance(played_at, str):
        raise GameParseError("played_at must be an ISO 8601 string")

    parsed = parse(game, source, record.get("raw"))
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
) -> dict:
    """The full item for a result, parsed from its best source.

    Pass `parsed` when it's already been parsed from that source, to skip
    parsing it again.
    """
    best = best_source(sources)
    if parsed is None:
        parsed = parse(game, best, sources[best])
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
        "parser_version": PARSER_VERSION,
        "created_at": created_at,
        "updated_at": updated_at,
    }
    if played_at:
        item["played_at"] = played_at
    return to_dynamo(item)


def put_results_batch(records: list[dict]) -> dict:
    """Write many prepared results at once (see prepare_record).

    Returns ``{"created": n, "upgraded": n, "unchanged": n, "results": [...]}``
    with one ``{game, puzzle, puzzle_date, player, status}`` per record, in
    order. A result is ``upgraded`` when the new source outranks every source
    it had, which re-parses it from that source. A lower-ranked new source is
    still kept in ``sources``, but the result itself is ``unchanged``.

    Like put_solves_batch, records are grouped by game, and each group costs one
    range Query over the dates it spans plus BatchWriteItem calls. Records for
    the same key within one batch are merged in order before writing, since
    BatchWriteItem rejects two writes to one key in a request.
    """
    by_game: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    for index, record in enumerate(records):
        by_game[record["game"]].append((index, record))

    now = iso_now()
    statuses: list[dict | None] = [None] * len(records)
    to_write: dict[tuple[str, str], dict] = {}

    for game, game_records in by_game.items():
        dates = [record["puzzle_date"] for _, record in game_records]
        stored = {
            item["sk"]: item for item in _existing_results(game, min(dates), max(dates))
        }

        for index, record in game_records:
            sk = result_sk(record["puzzle_date"], record["player"])
            current = to_write.get((game, sk)) or stored.get(sk)

            if current is None:
                item = make_result_item(
                    game=game,
                    player=record["player"],
                    puzzle_date=record["puzzle_date"],
                    sources={record["source"]: record["raw"]},
                    played_at=record["played_at"],
                    created_at=now,
                    updated_at=now,
                    parsed=record["parsed"],
                )
                status = "created"
            elif record["source"] in current["sources"]:
                item, status = None, "unchanged"
            else:
                sources = {**current["sources"], record["source"]: record["raw"]}
                upgraded = best_source(sources) != current["best_source"]
                item = make_result_item(
                    game=game,
                    player=record["player"],
                    puzzle_date=record["puzzle_date"],
                    sources=sources,
                    played_at=current.get("played_at") or record["played_at"],
                    created_at=current.get("created_at", now),
                    updated_at=now,
                    parsed=record["parsed"] if upgraded else current.get("parsed"),
                )
                status = "upgraded" if upgraded else "unchanged"

            if item is not None:
                to_write[(game, sk)] = item

            result = item or current
            statuses[index] = {
                "game": game,
                "puzzle": result.get("puzzle"),
                "puzzle_date": record["puzzle_date"],
                "player": record["player"],
                "status": status,
            }

    if to_write:
        with _TABLE.batch_writer() as batch:
            for item in to_write.values():
                batch.put_item(Item=item)

    counts = {"created": 0, "upgraded": 0, "unchanged": 0}
    for status in statuses:
        counts[status["status"]] += 1
    return {**counts, "results": statuses}


def _existing_results(game: str, date_from: str, date_to: str) -> list[dict]:
    """Every stored result for `game` between two puzzle dates, all players."""
    return query_all(
        _TABLE,
        KeyConditionExpression=Key("pk").eq(result_pk(game))
        & Key("sk").between(f"DATE#{date_from}#", f"DATE#{date_to}#~"),
    )


def list_results(
    game: str | None = None,
    player: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict]:
    """Results for one game (or every game), optionally for one player and
    within an inclusive puzzle date range. Either end of the range can be
    left open. Sorted by game, then date."""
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

    Results whose best source no longer parses keep their old parse, so one
    bad parser change can't wipe history. Returns how many were rewritten.
    """
    now = iso_now()
    rewritten = []
    for item in list_results(game=game):
        if int(item.get("parser_version", 0)) >= PARSER_VERSION:
            continue
        try:
            new_item = make_result_item(
                game=item["game"],
                player=item["player"],
                puzzle_date=item["puzzle_date"],
                sources=from_dynamo(item["sources"]),
                played_at=item.get("played_at"),
                created_at=item.get("created_at", now),
                updated_at=now,
            )
        except GameParseError:
            continue
        rewritten.append(new_item)

    if rewritten:
        with _TABLE.batch_writer() as batch:
            for item in rewritten:
                batch.put_item(Item=item)
    return len(rewritten)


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


def _is_date(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True
