"""Backfill daily game results into the activity table.

Inputs, any combination:
  --log PATH     the vault's Personal/Game log.md, read directly (raw share
                 text is the source of truth, and games.json only knows the
                 games the prototype's parsers did)
  --vault PATH   the vault prototype's games.json (for its Backfill rows)
  --krillion PATH
                 Krillion's krillion:stats:v1 localStorage value, as JSON or
                 as copied from Safari's console (a quoted string, "= $1")
  --nyt PATH     a JSON file of NYT state objects: {"states": [...]} or a list,
                 as returned by /svc/games/state/<game>/latests
  --snapshot PATH --snapshot-date YYYY-MM-DD
                 NYT's player.stats block, stored as a game_snapshot

By default this is a dry run: everything is parsed and written to an
in-memory table (moto), and the summary shows what a real run would do,
apart from results that already exist in prod. Pass --write to write to
the real table named by ACTIVITY_TABLE, with AWS credentials set.

  uv run scripts/backfill_games.py --vault games.json --nyt nyt.json
  ACTIVITY_TABLE=statistician-activity-records \\
    uv run scripts/backfill_games.py --vault games.json --nyt nyt.json --write
"""

import argparse
import json
import os
import re
import sys
from datetime import date
from collections import Counter
from pathlib import Path

VAULT_GAMES = {
    "Wordle": "wordle",
    "Connections": "connections",
    "Krillion": "krillion",
    "Chainle": "chainle",
    "Perceptle": "perceptle",
    "Pour": "pour",
    "Truth Sweeper": "truth_sweeper",
    "Poople": "poople",
}
# No longer tracked (Ben, 2026-12-19): skipped quietly.
DROPPED_GAMES = {"Size It Up", "Plain"}
NYT_GAMES = {
    "wordleV2": "wordle",
    "connections": "connections",
    "crossword_mini": "crossword_mini",
    "crossword_midi": "crossword_midi",
    "crossword_daily": "crossword_daily",
}


_LOG_ENTRY = re.compile(r"^## (\S+)\n```\n(.*?)\n```", re.MULTILINE | re.DOTALL)


def log_records(path: Path) -> tuple[list[dict], list[tuple]]:
    """Every entry in the Game log, and the ones no parser takes. An entry's
    heading is when it was logged, which dates games whose share text has no
    puzzle number (or no year)."""
    from common.games_parse import detect_game

    records, unknown = [], []
    for logged, raw in _LOG_ENTRY.findall(path.read_text()):
        if raw.startswith(("Size It Up", "Plain #")):
            continue  # dropped
        game = detect_game(raw)
        if game is None:
            unknown.append(("?", "share_text", f"no parser for entry logged {logged}: {raw.splitlines()[0]!r}"))
            continue
        records.append(
            {"game": game, "source": "share_text", "raw": raw, "puzzle_date": logged[:10], "played_at": logged}
        )
    return records, unknown


def krillion_records(path: Path) -> list[dict]:
    from common.games_parse import krillion_entries

    text = re.sub(r"\s*=\s*\$\d+\s*$", "", path.read_text().strip())
    value = json.loads(text)
    if isinstance(value, str):  # the console shows the stored string, quoted
        value = json.loads(value)
    return [
        {"game": "krillion", "source": "krillion_local", "raw": entry}
        for entry in krillion_entries(value)
    ]


def vault_records(path: Path) -> list[dict]:
    plays = json.loads(path.read_text())["plays"]
    records = []
    for play in plays:
        if play["game"] in DROPPED_GAMES:
            continue
        game = VAULT_GAMES.get(play["game"])
        if game is None:
            print(f"skipping unknown vault game {play['game']!r}", file=sys.stderr)
            continue
        record = {
            "game": game,
            "source": "share_text" if play["source"] == "log" else "backfill",
            "raw": play["raw"],
            "puzzle_date": play["date"],
        }
        if play.get("logged"):
            record["played_at"] = play["logged"]
        records.append(record)
    return records


def nyt_records(path: Path) -> tuple[list[dict], int]:
    """Records for every NYT state worth keeping, and how many were skipped:
    crosswords that were opened but never started, and Wordles and
    Connections with no guesses."""
    data = json.loads(path.read_text())
    states = data["states"] if isinstance(data, dict) else data
    records, skipped = [], 0
    for state in states:
        game = NYT_GAMES.get(state.get("game"))
        game_data = state.get("game_data") or {}
        played = (
            bool(game_data.get("firstSolve"))
            or bool(game_data.get("completionFraction") or game_data.get("playTimeSeconds"))
            if game and game.startswith("crossword")
            else any(game_data.get("boardState") or []) or bool(game_data.get("guesses"))
        )
        if game is None or not played:
            skipped += 1
            continue
        records.append({"game": game, "source": "nyt_state", "raw": state})
    return records, skipped


def iso_date(value: str) -> str:
    """argparse type: a strict YYYY-MM-DD date."""
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f"{value!r} is not a YYYY-MM-DD date")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--vault", type=Path)
    parser.add_argument("--krillion", type=Path)
    parser.add_argument("--nyt", type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--snapshot-date", type=iso_date)
    parser.add_argument("--write", action="store_true", help="write to the real ACTIVITY_TABLE")
    args = parser.parse_args()

    if args.snapshot and not args.snapshot_date:
        parser.error("--snapshot needs --snapshot-date")

    if not args.write:
        _start_dry_run()
    elif "ACTIVITY_TABLE" not in os.environ:
        parser.error("--write needs ACTIVITY_TABLE set")

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "funcs"))
    from common.games_parse import GameParseError
    from common.games_table import prepare_record, put_results_batch, put_snapshot

    raw_records, errors = [], []
    if args.log:
        logged, unknown = log_records(args.log)
        raw_records += logged
        errors += unknown
    if args.vault:
        raw_records += vault_records(args.vault)
    if args.krillion:
        raw_records += krillion_records(args.krillion)
    if args.nyt:
        nyt, skipped = nyt_records(args.nyt)
        raw_records += nyt
        print(f"skipped {skipped} NYT states that were opened but not played", file=sys.stderr)

    prepared, warnings = [], []
    for record in raw_records:
        try:
            ready = prepare_record(record)
        except GameParseError as error:
            errors.append((record["game"], record["source"], str(error)))
            continue
        prepared.append(ready)
        for warning in ready["parsed"]["warnings"]:
            warnings.append((ready["game"], ready["puzzle_date"], warning))

    totals = Counter()
    by_game = Counter()
    for start in range(0, len(prepared), 500):
        written = put_results_batch(prepared[start : start + 500])
        for result in written["results"]:
            totals[result["status"]] += 1
            by_game[(result["game"], result["status"])] += 1

    if args.snapshot:
        put_snapshot(args.snapshot_date, json.loads(args.snapshot.read_text()))
        print(f"snapshot saved for {args.snapshot_date}", file=sys.stderr)

    mode = "WROTE" if args.write else "DRY RUN (nothing written)"
    print(f"{mode}: {dict(totals)} from {len(raw_records)} records")
    for (game, status), count in sorted(by_game.items()):
        print(f"  {game:16} {status:9} {count}")
    for warning in warnings:
        print("WARN", *warning)
    for error in errors:
        print("ERROR", *error)
    if errors:
        sys.exit(f"{len(errors)} records failed to parse")


def _start_dry_run() -> None:
    os.environ.update(
        AWS_ACCESS_KEY_ID="dry-run",
        AWS_SECRET_ACCESS_KEY="dry-run",
        AWS_DEFAULT_REGION="us-east-1",
        ACTIVITY_TABLE="dry-run-activity",
    )
    import boto3
    from moto import mock_aws

    mock_aws().start()
    boto3.resource("dynamodb").create_table(
        TableName="dry-run-activity",
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
        AttributeDefinitions=[
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )


if __name__ == "__main__":
    main()
