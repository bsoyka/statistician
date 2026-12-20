from datetime import date, datetime
from decimal import Decimal

from common.games_parse import detect_game, parse
from common.games_stats import compute_game_stats, compute_overall_stats


def results_from_log(game_log, game=None):
    """Results shaped like stored items, from the copied game log."""
    results = []
    for timestamp, text in game_log:
        g = detect_game(text)
        if game and g != game:
            continue
        parsed = parse(g, "share_text", text)
        results.append(
            {
                "game": g,
                "puzzle_date": parsed["puzzle_date"] or timestamp[:10],
                "played_at": timestamp,
                "parsed": parsed,
            }
        )
    return results


def test_no_results_no_stats():
    assert compute_game_stats("wordle", []) == {}
    assert compute_overall_stats([]) == {}


def test_connections(game_log):
    stats = compute_game_stats("connections", results_from_log(game_log, "connections"), today=date(2026, 12, 19))
    assert stats["played_total"] == 7
    assert stats["solved_total"] == 6
    assert stats["win_rate_pct"] == 86
    assert stats["perfect_total"] == 3
    assert stats["avg_mistakes"] == Decimal("1.00")  # 0+0+1+0+1+4+1 over 7
    assert stats["purple_first_pct"] == 17
    assert stats["reverse_rainbow_pct"] == 17
    assert stats["intended_order_pct"] == 17
    assert stats["avg_solve_position_yellow"] == Decimal("1.83")  # 1, 4, 1, 2, 1, 2
    assert stats["most_mixed_colors"] == "blue/purple"
    assert stats["most_mixed_colors_total"] == 7
    assert stats["max_streak"] == 3  # 10-28 to 10-30
    assert stats["current_streak"] == 1


def test_wordle_from_share_text(game_log):
    stats = compute_game_stats("wordle", results_from_log(game_log, "wordle"))
    assert stats["played_total"] == 3
    assert stats["avg_guesses"] == Decimal("4.67")
    assert stats["guesses_6_total"] == 1
    assert stats["guesses_4_total"] == 2
    assert stats["hard_mode_pct"] == 100
    assert stats["avg_guesses_wed"] == Decimal("6.00")  # 2026-10-28
    assert "avg_letters_known_after_2" not in stats  # share text has no words


def test_wordle_letters_known_from_nyt_state(nyt_states):
    parsed = parse("wordle", "nyt_state", nyt_states["wordle_2026_10_30"])
    stats = compute_game_stats("wordle", [{"puzzle_date": "2026-10-30", "parsed": parsed}])
    # slate + slope against slide: s, l, e
    assert stats["avg_letters_known_after_2"] == Decimal("3.00")


def test_krillion(game_log):
    stats = compute_game_stats("krillion", results_from_log(game_log, "krillion"), today=date(2026, 12, 19))
    assert stats["played_total"] == 10
    assert stats["best_score"] == 410
    assert stats["avg_score"] == Decimal("309.00")
    assert stats["tier_schooler_total"] == 28
    assert stats["tier_deep_cut_total"] == 10
    assert "win_rate_pct" not in stats  # Krillion can't be lost
    assert stats["avg_round_1"] == Decimal("41.50")
    assert stats["current_streak"] == 1


def test_perceptle(game_log):
    stats = compute_game_stats("perceptle", results_from_log(game_log, "perceptle"))
    assert stats["avg_count"] == Decimal("84.00")  # 87, 81
    assert stats["avg_tempo"] == Decimal("34.50")
    assert (stats["best_test"], stats["worst_test"]) == ("split", "tempo")
    assert stats["most_common_grade"] == "B"


def test_scored_games_have_no_win_stats(game_log):
    for game in ("pour", "chainle", "poople", "perceptle"):
        stats = compute_game_stats(game, results_from_log(game_log, game), today=date(2026, 12, 19))
        assert not {"solved_total", "win_rate_pct", "current_win_streak"} & stats.keys(), game


def test_pour_and_chainle_tiers(game_log):
    pour = compute_game_stats("pour", results_from_log(game_log, "pour"))
    assert (pour["tier_perfect_total"], pour["tier_rough_total"], pour["tier_way_off_total"]) == (3, 3, 1)
    chainle = compute_game_stats("chainle", results_from_log(game_log, "chainle"))
    assert (chainle["tier_red_total"], chainle["tier_yellow_total"]) == (2, 6)
    assert chainle["avg_tier_rank_pair_1"] == Decimal("1.50")  # orange, red
    assert chainle["avg_percentile"] == Decimal("30.50")


def test_poople_par(game_log):
    stats = compute_game_stats("poople", results_from_log(game_log, "poople"))
    assert stats["avg_over_par"] == Decimal("0.50")  # 5/5, 6/5
    assert stats["at_par_pct"] == 50


def test_new_games(game_log):
    for game, key, value in (
        ("freehand", "avg_timed", Decimal("29.00")),
        ("vocalstim", "avg_cue_offset_s", Decimal("0.43")),
        ("hueman", "best_level", 15),
        ("tempotuner", "avg_bpm_error", Decimal("1.00")),
        ("dialed_time", "best_score", Decimal("47.96")),
    ):
        assert compute_game_stats(game, results_from_log(game_log, game))[key] == value, game


def test_crossword(nyt_states):
    results = [
        {"puzzle_date": s["print_date"], "parsed": parse(game, "nyt_state", s)}
        for game, s in (
            ("crossword_mini", nyt_states["mini_2026_12_19"]),
            ("crossword_mini", nyt_states["mini_2026_12_09_unfinished"]),
        )
    ]
    stats = compute_game_stats("crossword_mini", results, today=date(2026, 12, 19))
    assert stats["played_total"] == 2
    assert stats["solved_total"] == 1
    assert stats["best_time_s"] == 67
    assert stats["best_time_s_sat"] == 67
    assert stats["clean_pct"] == 100
    assert stats["current_win_streak"] == 1
    assert stats["best_score"] == -67


def test_overall(game_log):
    stats = compute_overall_stats(results_from_log(game_log), today=date(2026, 12, 19))
    assert stats["results_total"] == 36
    assert stats["games_played_total"] == 14
    assert stats["days_played_total"] == 11
    assert stats["current_streak_days"] == 1
    assert stats["favorite_time_of_day"] == "morning"
    assert sum(stats[f"played_{n}_pct"] for n in ("morning", "afternoon", "evening", "night")) in (99, 100, 101)


# --- Review fixes -----------------------------------------------------------


def wordle_day(day, text, played_at=None):
    parsed = parse("wordle", "share_text", text)
    return {"game": "wordle", "puzzle_date": day, "played_at": played_at, "parsed": parsed}


def test_a_loss_ends_the_current_win_streak():
    results = [
        wordle_day("2026-12-17", "Wordle 1,997 3/6"),
        wordle_day("2026-12-18", "Wordle 1,998 4/6"),
        wordle_day("2026-12-19", "Wordle 1,999 X/6"),
    ]
    stats = compute_game_stats("wordle", results, today=date(2026, 12, 19))
    assert stats["current_win_streak"] == 0
    assert stats["max_win_streak"] == 2
    assert stats["current_streak"] == 3  # played, though


def test_an_unfinished_crossword_doesnt_end_a_win_streak(nyt_states):
    solved = parse("crossword_mini", "nyt_state", nyt_states["mini_2026_12_19"])
    unfinished = parse("crossword_mini", "nyt_state", nyt_states["mini_2026_12_09_unfinished"])
    results = [
        {"puzzle_date": "2026-12-18", "parsed": solved},
        {"puzzle_date": "2026-12-19", "parsed": unfinished},
    ]
    assert compute_game_stats("crossword_mini", results, today=date(2026, 12, 19))["current_win_streak"] == 1


def test_today_is_the_local_date(monkeypatch):
    from common import games_stats

    assert games_stats.local_today() == datetime.now(games_stats.LOCAL_TZ).date()


def test_days_played_count_when_played_not_puzzle_dates():
    """Three archive puzzles caught up in one evening are one day played."""
    results = [
        wordle_day("2026-12-10", "Wordle 1,990 3/6", "2026-12-19T20:00:00-06:00"),
        wordle_day("2026-12-11", "Wordle 1,991 3/6", "2026-12-19T20:05:00-06:00"),
        wordle_day("2026-12-12", "Wordle 1,992 3/6", "2026-12-20T02:10:00Z"),  # 20:10 Chicago
    ]
    stats = compute_overall_stats(results, today=date(2026, 12, 19))
    assert stats["days_played_total"] == 1
    assert stats["current_streak_days"] == 1


def test_unfinished_games_dont_count_against_the_win_rate():
    won = parse("wordle", "share_text", "Wordle 1,998 4/6")
    unfinished = {**won, "solved": False, "complete": False, "guesses": None}
    results = [
        {"puzzle_date": "2026-12-18", "parsed": won},
        {"puzzle_date": "2026-12-19", "parsed": unfinished},
    ]
    stats = compute_game_stats("wordle", results, today=date(2026, 12, 19))
    assert (stats["played_total"], stats["win_rate_pct"], stats["unfinished_total"]) == (2, 100, 1)
    assert stats["current_win_streak"] == 1


def test_unfinished_games_arent_losses_in_game_stats():
    lost = parse("wordle", "share_text", "Wordle 1,997 X/6")
    abandoned = {**parse("wordle", "share_text", "Wordle 1,998 4/6"), "solved": False, "complete": False, "guesses": None}
    results = [{"puzzle_date": "2026-12-17", "parsed": lost}, {"puzzle_date": "2026-12-18", "parsed": abandoned}]
    assert compute_game_stats("wordle", results)["guesses_x_total"] == 1

    finished = parse("connections", "share_text", "Connections\nPuzzle #1\n🟨🟨🟨🟨\n🟩🟩🟩🟩\n🟦🟦🟦🟦\n🟪🟪🟪🟪")
    stuck = {**finished, "solved": False, "complete": False, "mistakes": 3}
    results = [{"puzzle_date": "2026-12-17", "parsed": finished}, {"puzzle_date": "2026-12-18", "parsed": stuck}]
    assert compute_game_stats("connections", results)["avg_mistakes"] == Decimal("0.00")


def test_an_impossible_mini_time_counts_as_solved_but_not_timed(nyt_states):
    state = nyt_states["mini_2026_12_19"]
    two = {**state, "game_data": {**state["game_data"], "firstSolve": 2, "playTimeSeconds": 2}}
    fast, normal = parse("crossword_mini", "nyt_state", two), parse("crossword_mini", "nyt_state", state)
    assert fast["time_suspect"] and fast["score"] is None and fast["solved"]
    results = [{"puzzle_date": "2026-12-18", "parsed": fast}, {"puzzle_date": "2026-12-19", "parsed": normal}]
    stats = compute_game_stats("crossword_mini", results, today=date(2026, 12, 19))
    assert (stats["solved_total"], stats["best_time_s"], stats["suspect_time_total"]) == (2, 67, 1)
    assert stats["best_score"] == -67
