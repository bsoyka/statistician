from decimal import Decimal

import pytest
from common import games_table
from common.games_parse import PARSER_VERSION, GameParseError
from common.games_table import (
    list_players,
    list_results,
    list_snapshots,
    prepare_record,
    put_player,
    put_results_batch,
    put_snapshot,
    reparse_stale_results,
)

WORDLE_1959 = "Wordle 1,959 4/6*\n\n🟩🟩⬛⬛🟩\n🟩🟩⬛⬛🟩\n🟩🟩🟩⬛🟩\n🟩🟩🟩🟩🟩"
POUR_72 = "Pour #72 · 353/500\n⭐⭐⬛🟥🟧\nhttps://mayhex.gg/pour/"
# HUEMAN has no known puzzle-one date, so its results need one supplied.
HUEMAN_193 = "HUEMAN #193 🎨\nLevel 15 of 60 · 0:33 · Top 6%"


def share(game, raw, **extra):
    return prepare_record({"game": game, "source": "share_text", "raw": raw, **extra})


def stored(game, puzzle_date, player="ben"):
    return games_table._TABLE.get_item(
        Key={"pk": f"ACTIVITY#GAME#{game}", "sk": f"DATE#{puzzle_date}#PLAYER#{player}"}
    ).get("Item")


def test_create_then_resend_is_unchanged():
    first = put_results_batch([share("wordle", WORDLE_1959)])
    assert first["created"] == 1
    assert first["results"] == [
        {"game": "wordle", "puzzle": "1959", "puzzle_date": "2026-10-30", "player": "ben", "status": "created"}
    ]

    item = stored("wordle", "2026-10-30")
    assert item["entity_type"] == "game_result"
    assert item["best_source"] == "share_text"
    assert item["sources"] == {"share_text": WORDLE_1959}
    assert item["parsed"]["guesses"] == 4
    assert item["parser_version"] == PARSER_VERSION

    again = put_results_batch([share("wordle", WORDLE_1959)])
    assert (again["created"], again["upgraded"], again["unchanged"]) == (0, 0, 1)


def test_first_copy_of_a_source_wins():
    put_results_batch([share("wordle", WORDLE_1959)])
    put_results_batch([share("wordle", "Wordle 1,959 6/6")])
    assert stored("wordle", "2026-10-30")["parsed"]["guesses"] == 4


def test_richer_source_upgrades_and_keeps_both(nyt_states):
    put_results_batch([share("wordle", WORDLE_1959)])
    created_at = stored("wordle", "2026-10-30")["created_at"]

    state = nyt_states["wordle_2026_10_30"]
    result = put_results_batch(
        [prepare_record({"game": "wordle", "source": "nyt_state", "raw": state})]
    )
    assert result["upgraded"] == 1

    item = stored("wordle", "2026-10-30")
    assert item["best_source"] == "nyt_state"
    assert set(item["sources"]) == {"share_text", "nyt_state"}
    assert item["parsed"]["guess_words"] == ["slate", "slope", "slime", "slide"]
    assert item["played_at"] == "2026-10-30T14:21:57Z"
    assert item["created_at"] == created_at


def test_poorer_source_is_kept_without_changing_the_result(nyt_states):
    state = nyt_states["wordle_2026_10_30"]
    put_results_batch([prepare_record({"game": "wordle", "source": "nyt_state", "raw": state})])

    result = put_results_batch([share("wordle", WORDLE_1959)])
    assert result["unchanged"] == 1

    item = stored("wordle", "2026-10-30")
    assert item["best_source"] == "nyt_state"
    assert set(item["sources"]) == {"share_text", "nyt_state"}
    assert "guess_words" in item["parsed"]


def test_duplicates_within_one_batch_are_merged(nyt_states):
    state = nyt_states["wordle_2026_10_30"]
    result = put_results_batch(
        [
            share("wordle", WORDLE_1959),
            share("wordle", WORDLE_1959),
            prepare_record({"game": "wordle", "source": "nyt_state", "raw": state}),
        ]
    )
    assert [r["status"] for r in result["results"]] == ["created", "unchanged", "upgraded"]
    assert set(stored("wordle", "2026-10-30")["sources"]) == {"share_text", "nyt_state"}


def test_players_get_separate_results():
    put_results_batch(
        [
            share("wordle", WORDLE_1959),
            share("wordle", "Wordle 1,959 3/6", player="sam"),
        ]
    )
    assert stored("wordle", "2026-10-30")["parsed"]["guesses"] == 4
    assert stored("wordle", "2026-10-30", "sam")["parsed"]["guesses"] == 3

    assert len(list_results("wordle")) == 2
    assert [r["player"] for r in list_results("wordle", player="sam")] == ["sam"]


def test_puzzle_date_rules():
    # Required when the puzzle number doesn't say.
    with pytest.raises(GameParseError):
        share("hueman", HUEMAN_193)
    assert share("hueman", HUEMAN_193, puzzle_date="2026-12-19")["puzzle_date"] == "2026-12-19"

    # The number wins over a supplied date, with a warning.
    late = share("wordle", WORDLE_1959, puzzle_date="2026-11-01")
    assert late["puzzle_date"] == "2026-10-30"
    assert late["parsed"]["warnings"]


@pytest.mark.parametrize(
    "record",
    [
        "not an object",
        {"game": "tetris", "source": "share_text", "raw": "x"},
        {"game": "wordle", "source": "carrier_pigeon", "raw": "x"},
        {"game": "wordle", "source": "share_text", "raw": WORDLE_1959, "player": "Not A Slug"},
        {"game": "wordle", "source": "share_text", "raw": WORDLE_1959, "puzzle_date": "yesterday"},
        {"game": "wordle", "source": "share_text", "raw": "Connections\nPuzzle #1"},
    ],
)
def test_invalid_records_are_rejected(record):
    with pytest.raises(GameParseError):
        prepare_record(record)


def test_crossword_board_isnt_stored_and_floats_are_decimal(nyt_states):
    state = nyt_states["mini_2026_12_09_unfinished"]
    put_results_batch([prepare_record({"game": "crossword_mini", "source": "nyt_state", "raw": state})])

    game_data = stored("crossword_mini", "2026-12-09")["sources"]["nyt_state"]["game_data"]
    assert "cells" not in game_data
    assert isinstance(game_data["completionFraction"], Decimal)


def test_list_results_date_range():
    put_results_batch(
        [
            share("pour", POUR_72, puzzle_date="2026-12-11"),
            share("pour", "Pour #73 · 400/500\n⭐⭐⭐⭐⭐", puzzle_date="2026-12-12"),
            share("pour", "Pour #74 · 100/500\n⬛⬛⬛⬛⬛", puzzle_date="2026-12-13"),
        ]
    )
    assert [r["puzzle"] for r in list_results("pour", date_from="2026-12-12", date_to="2026-12-12")] == ["73"]
    assert [r["puzzle"] for r in list_results("pour", date_from="2026-12-12")] == ["73", "74"]
    assert [r["puzzle"] for r in list_results("pour", date_to="2026-12-11")] == ["72"]
    assert len(list_results()) == 3


def test_stale_results_are_reparsed(monkeypatch, nyt_states):
    put_results_batch(
        [
            share("wordle", WORDLE_1959),
            prepare_record(
                {"game": "connections", "source": "nyt_state", "raw": nyt_states["connections_2026_11_10"]}
            ),
        ]
    )
    # Pretend the stored parse came from an older, buggier parser.
    games_table._TABLE.update_item(
        Key={"pk": "ACTIVITY#GAME#wordle", "sk": "DATE#2026-10-30#PLAYER#ben"},
        UpdateExpression="SET parser_version = :v, parsed.guesses = :g",
        ExpressionAttributeValues={":v": 0, ":g": 99},
    )

    assert reparse_stale_results() == 1
    item = stored("wordle", "2026-10-30")
    assert item["parsed"]["guesses"] == 4
    assert item["parser_version"] == PARSER_VERSION
    assert reparse_stale_results() == 0


def test_reparse_round_trips_decimals(nyt_states):
    """A stored crossword (with Decimal fields) re-parses the same as when it
    arrived."""
    state = nyt_states["mini_2026_12_09_unfinished"]
    put_results_batch([prepare_record({"game": "crossword_mini", "source": "nyt_state", "raw": state})])
    before = stored("crossword_mini", "2026-12-09")["parsed"]

    games_table._TABLE.update_item(
        Key={"pk": "ACTIVITY#GAME#crossword_mini", "sk": "DATE#2026-12-09#PLAYER#ben"},
        UpdateExpression="SET parser_version = :v",
        ExpressionAttributeValues={":v": 0},
    )
    assert reparse_stale_results("crossword_mini") == 1
    assert stored("crossword_mini", "2026-12-09")["parsed"] == before


def test_players():
    put_player("sam", "Sam")
    put_player("sam", "Samantha")
    put_player("ben", "Ben")
    players = {p["player"]: p["display_name"] for p in list_players()}
    assert players == {"ben": "Ben", "sam": "Samantha"}

    with pytest.raises(ValueError):
        put_player("Bad Slug", "x")


def test_snapshots():
    put_snapshot("2026-12-19", {"crossword_mini": {"solved": 120, "avg": 45.5}})
    [snapshot] = list_snapshots()
    assert snapshot["entity_type"] == "game_snapshot"
    assert snapshot["stats"]["crossword_mini"]["avg"] == Decimal("45.5")


# --- Review fixes -----------------------------------------------------------


@pytest.mark.parametrize(
    "record",
    [
        {"game": "wordle", "source": [], "raw": WORDLE_1959},
        {"game": ["wordle"], "source": "share_text", "raw": WORDLE_1959},
        {"game": "pour", "source": "share_text", "raw": POUR_72, "puzzle_date": "20261211"},
    ],
)
def test_malformed_records_are_parse_errors(record):
    with pytest.raises(GameParseError):
        prepare_record(record)


def test_keeping_an_old_parse_keeps_its_old_version():
    put_results_batch([share("wordle", WORDLE_1959)])
    games_table._TABLE.update_item(
        Key={"pk": "ACTIVITY#GAME#wordle", "sk": "DATE#2026-10-30#PLAYER#ben"},
        UpdateExpression="SET parser_version = :v",
        ExpressionAttributeValues={":v": 0},
    )
    put_results_batch(
        [prepare_record({"game": "wordle", "source": "backfill", "raw": "Wordle 1959 4/6*"})]
    )
    assert stored("wordle", "2026-10-30")["parser_version"] == 0
    assert reparse_stale_results() == 1


def test_a_concurrent_write_is_merged_not_overwritten(monkeypatch, nyt_states):
    """Another writer adds nyt_state after this batch has read the item. The
    conditional put fails, so the batch re-reads and merges both sources."""
    put_results_batch([share("wordle", WORDLE_1959)])
    stale = games_table._existing_results("wordle", "2026-10-30", "2026-10-30")

    put_results_batch(
        [prepare_record({"game": "wordle", "source": "nyt_state", "raw": nyt_states["wordle_2026_10_30"]})]
    )
    monkeypatch.setattr(games_table, "_existing_results", lambda *args: stale)
    result = put_results_batch(
        [prepare_record({"game": "wordle", "source": "backfill", "raw": "Wordle 1959 4/6*"})]
    )

    assert result["unchanged"] == 1
    item = stored("wordle", "2026-10-30")
    assert set(item["sources"]) == {"share_text", "nyt_state", "backfill"}
    assert item["best_source"] == "nyt_state"


def test_reparse_moves_a_result_whose_date_changed(monkeypatch):
    """HUEMAN gains a known epoch: the stored result moves from the logged
    date to the date its number implies, merging with a copy already there."""
    put_results_batch([share("hueman", HUEMAN_193, puzzle_date="2026-12-20")])
    games_table._TABLE.update_item(
        Key={"pk": "ACTIVITY#GAME#hueman", "sk": "DATE#2026-12-20#PLAYER#ben"},
        UpdateExpression="SET parser_version = :v",
        ExpressionAttributeValues={":v": 0},
    )

    from common import games_parse
    from datetime import date

    monkeypatch.setitem(games_parse.PUZZLE_ONE, "hueman", date(2026, 6, 10))  # #193 = 2026-12-19
    put_results_batch(
        [prepare_record({"game": "hueman", "source": "backfill", "raw": "HUEMAN #193\nLevel 14 of 60 · 0:40"})]
    )

    assert reparse_stale_results("hueman") == 1
    assert stored("hueman", "2026-12-20") is None
    moved = stored("hueman", "2026-12-19")
    assert set(moved["sources"]) == {"share_text", "backfill"}
    assert moved["best_source"] == "share_text"
    assert moved["parsed"]["level"] == 15


def test_reversed_range_matches_nothing():
    put_results_batch([share("pour", POUR_72, puzzle_date="2026-12-11")])
    assert list_results("pour", date_from="2026-12-31", date_to="2026-12-01") == []


def test_snapshot_dates_are_validated():
    with pytest.raises(ValueError):
        put_snapshot("2026-02-30", {"x": 1})


@pytest.mark.parametrize(
    "logged,expected",
    [("2026-12-20", "2026-12-19"), ("2026-12-19", "2026-12-19"), ("2027-01-02", "2026-12-19")],
)
def test_dialed_dates_come_from_the_share(logged, expected):
    """A late log keeps the share's own day, across a new year too."""
    record = share("dialed_time", "Time Daily — Dec 19\n47.96/50 🟨🟩🟩🟩🟩", puzzle_date=logged)
    assert record["puzzle_date"] == expected
