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
    assert stats["played_total"] == 6
    assert stats["solved_total"] == 5
    assert stats["win_rate_pct"] == 83
    assert stats["perfect_total"] == 3
    assert stats["avg_mistakes"] == Decimal("1.00")  # 0+0+1+0+1+4 over 6
    assert stats["purple_first_pct"] == 20
    assert stats["reverse_rainbow_pct"] == 20
    assert stats["intended_order_pct"] == 20
    assert stats["avg_solve_position_yellow"] == Decimal("1.80")  # 1, 4, 1, 2, 1
    assert stats["most_mixed_colors"] == "blue/purple"
    assert stats["most_mixed_colors_total"] == 6
    assert stats["max_streak"] == 3  # 10-28 to 10-30
    assert stats["current_streak"] == 0


def test_wordle_from_share_text(game_log):
    stats = compute_game_stats("wordle", results_from_log(game_log, "wordle"))
    assert stats["played_total"] == 2
    assert stats["avg_guesses"] == Decimal("5.00")
    assert stats["guesses_6_total"] == 1
    assert stats["guesses_4_total"] == 1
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
    assert stats["tier_fish_total"] == 28
    assert stats["avg_round_1"] == Decimal("41.50")
    assert stats["current_streak"] == 1


def test_perceptle(game_log):
    stats = compute_game_stats("perceptle", results_from_log(game_log, "perceptle"))
    assert stats["category_1_emoji"] == "🔢"
    assert stats["category_1_avg"] == Decimal("87.00")
    assert stats["most_common_grade"] == "B"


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
    assert stats["results_total"] == 27
    assert stats["games_played_total"] == 10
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
