from datetime import date

import pytest
from common import games_table
from common.games_recompute import recompute_games
from common.games_table import prepare_record, put_results_batch
from common.stats_table import get_all_stats, get_public_stats
from conftest import load_handler

TODAY = date(2026, 12, 19)

BEN = [
    ("wordle", "Wordle 1,959 4/6*\n\n🟩🟩⬛⬛🟩\n🟩🟩⬛⬛🟩\n🟩🟩🟩⬛🟩\n🟩🟩🟩🟩🟩", None),
    ("connections", "Connections\nPuzzle #1235\n🟨🟨🟨🟨\n🟩🟩🟩🟩\n🟦🟦🟦🟦\n🟪🟪🟪🟪", None),
    ("krillion", "Krillion #157 🦐\n300\n\n🐟🦑🦑🦑🐟🐟🐟", None),
    ("perceptle", "Perceptle #147 🃏 - B (81)\n🔢 87  🎯 84  📐 98  🥁 48  ✂️ 88", "2026-12-11"),
]

# The roommate's results are deliberately distinctive: a perfect Wordle on a
# day Ben didn't play, a better Krillion on the same day, a game Ben has never
# played, and a Perceptle category Ben doesn't have.
ROOMMATE = [
    ("wordle", "Wordle 1,960 1/6\n\n🟩🟩🟩🟩🟩", None),
    ("wordle", "Wordle 1,959 2/6", None),
    ("krillion", "Krillion #157 🦐\n700\n\n🌟🌟🌟🌟🌟🌟🌟", None),
    ("pour", "Pour #72 · 499/500\n⭐⭐⭐⭐⭐", "2026-12-11"),
    ("perceptle", "Perceptle #148 🃏 - A+ (99)\n🦄 99", "2026-12-12"),
]


def log(entries, player):
    put_results_batch(
        [
            prepare_record(
                {
                    "game": game,
                    "source": "share_text",
                    "raw": raw,
                    "player": player,
                    "played_at": "2026-12-19T09:00:00-06:00",
                    **({"puzzle_date": d} if d else {}),
                }
            )
            for game, raw, d in entries
        ]
    )


def snapshot():
    return {item["stat_key"]: (item["value"], item.get("public")) for item in get_all_stats()}


def test_recompute_writes_private_game_stats():
    log(BEN, "ben")
    result = recompute_games(today=TODAY)

    stats = snapshot()
    assert stats["games.wordle.played_total"] == (1, False)
    assert stats["games.wordle.avg_guesses"][0] == 4
    assert stats["games.krillion.best_score"][0] == 300
    assert stats["games.all.days_played_total"][0] == 1  # all logged the same morning
    assert all(key.startswith("games.") for key in stats)
    assert set(result["stats"]) == set(stats)
    assert get_public_stats() == []


def test_roommate_results_never_reach_the_stats_table():
    log(BEN, "ben")
    recompute_games(today=TODAY)
    ben_only = snapshot()

    log(ROOMMATE, "sam")
    recompute_games(today=TODAY)
    with_roommate = snapshot()

    # Same keys, same values: nothing the roommate logged changed anything.
    assert with_roommate == ben_only
    assert not any(key.startswith("games.pour.") for key in with_roommate)
    assert with_roommate["games.wordle.best_score"][0] == 3  # Ben's 4, not Sam's 1
    assert with_roommate["games.krillion.best_score"][0] == 300  # not 700
    assert with_roommate["games.all.games_played_total"][0] == 4

    for item in get_all_stats():
        assert "sam" not in item["stat_key"]
        assert "sam" not in str(item.get("label"))
        assert "🦄" not in str(item["value"])


def test_a_stat_flipped_public_stays_public_and_ben_only():
    log(BEN, "ben")
    recompute_games(today=TODAY)
    stat_key = get_all_stats()[0]["stat_key"]
    from common.stats_table import put_stat

    put_stat(stat_key=stat_key, value=0, public=True)
    log(ROOMMATE, "sam")
    recompute_games(today=TODAY)
    [public] = get_public_stats()
    assert public["stat_key"] == stat_key
    assert snapshot()[stat_key][1] is True


def test_recompute_reparses_stale_results_first():
    log(BEN[:1], "ben")
    games_table._TABLE.update_item(
        Key={"pk": "ACTIVITY#GAME#wordle", "sk": "DATE#2026-10-30#PLAYER#ben"},
        UpdateExpression="SET parser_version = :v, parsed.guesses = :g",
        ExpressionAttributeValues={":v": 0, ":g": 6},
    )
    result = recompute_games("wordle", today=TODAY)
    assert result["reparsed"] == 1
    assert snapshot()["games.wordle.avg_guesses"][0] == 4
    assert "games.all.days_played_total" not in snapshot()  # one game only


def test_outside_api_failures_dont_block_game_stats():
    """Unsplash's parameter doesn't exist in the mock, so fetch_unsplash fails,
    the way it does when the API is down. Game stats are written anyway."""
    handler = load_handler("recompute_stats")
    log(BEN, "ben")

    with pytest.raises(Exception):
        handler.lambda_handler({}, None)

    assert "games.wordle.played_total" in snapshot()


def test_a_games_failure_still_lets_the_rest_run(monkeypatch):
    handler = load_handler("recompute_stats")

    def broken():
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(handler, "recompute_games", broken)
    monkeypatch.setattr(handler, "fetch_unsplash", lambda: {})
    monkeypatch.setattr(handler, "fetch_strava", lambda: {})

    with pytest.raises(RuntimeError, match="parser exploded"):
        handler.lambda_handler({}, None)

    assert "volunteering.overall.hours_total" in snapshot()


def test_stats_no_longer_produced_are_deleted():
    log(BEN[:1], "ben")
    recompute_games(today=TODAY)
    assert "games.wordle.avg_guesses" in snapshot()

    # The only Wordle turns out to have been a loss.
    games_table._TABLE.update_item(
        Key={"pk": "ACTIVITY#GAME#wordle", "sk": "DATE#2026-10-30#PLAYER#ben"},
        UpdateExpression="SET parsed.solved = :f, parsed.guesses = :n, parsed.score = :z",
        ExpressionAttributeValues={":f": False, ":n": None, ":z": 0},
    )
    result = recompute_games("wordle", today=TODAY)
    assert "games.wordle.avg_guesses" in result["deleted"]
    assert "games.wordle.avg_guesses" not in snapshot()


def test_a_single_game_recompute_leaves_other_games_alone():
    log(BEN, "ben")
    recompute_games(today=TODAY)
    before = snapshot()
    recompute_games("wordle", today=TODAY)
    assert snapshot() == before
