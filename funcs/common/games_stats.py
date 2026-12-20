"""Per-game stats, computed from a list of one player's results.

Everything here is a pure function of the results it's given, so the same
code serves both recompute (Ben's results only, written to the stats table)
and on-read comparisons between players (computed and returned, never
stored). Keys are relative, e.g. ``avg_guesses``; recompute prefixes them
with ``games.<game>.``.
"""

from collections import Counter
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import combinations
from zoneinfo import ZoneInfo

from common.games_parse import (
    CHAINLE_ROUNDS,
    CHAINLE_TIERS,
    CONNECTIONS_COLORS,
    CROSSWORDS,
    FREEHAND_ROUNDS,
    KRILLION_TIERS,
    PERCEPTLE_TESTS,
    POUR_TIERS,
    WIN_LOSS_GAMES,
)

# For timestamps with no offset of their own (NYT's are UTC), when working
# out time of day.
LOCAL_TZ = ZoneInfo("America/Chicago")

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIMES_OF_DAY = (("night", 0), ("morning", 5), ("afternoon", 12), ("evening", 17), ("night", 21))
RECENT = 7  # results in a "recent" average, for trends


def compute_game_stats(game: str, results: list[dict], today: date | None = None) -> dict:
    """Stats for one game from one player's results (stored items or anything
    with ``puzzle_date`` and ``parsed``). Returns {} for no results."""
    results = sorted(results, key=lambda r: r["puzzle_date"])
    if not results:
        return {}

    today = today or local_today()
    stats = {
        "played_total": len(results),
        **_streaks([r["puzzle_date"] for r in results], today, "streak"),
    }
    # Only games you can lose have a win rate worth reporting. As NYT does,
    # a Wordle or Connections left unfinished counts as neither a win nor a
    # loss (an unsolved crossword stays in: it's started but not solved).
    if game in WIN_LOSS_GAMES:
        finished = [
            r for r in results if game in CROSSWORDS or _p(r).get("complete", True)
        ]
        solved = sum(1 for r in finished if _p(r)["solved"])
        stats["solved_total"] = solved
        stats["win_rate_pct"] = _pct(solved, len(finished))
        stats["unfinished_total"] = len(results) - len(finished)
        stats.update(_win_streaks(game, results, today))

    scores = [_p(r)["score"] for r in results if _p(r)["score"] is not None]
    if scores:
        stats["best_score"] = _num(max(scores))
        stats["avg_score"] = _avg(scores)
        stats["avg_score_recent"] = _avg(scores[-RECENT:])

    specific = _GAME_STATS.get(game)
    if game in CROSSWORDS:
        specific = _crossword
    if specific:
        stats.update(specific(results))
    return {key: value for key, value in stats.items() if value is not None}


def compute_overall_stats(results: list[dict], today: date | None = None) -> dict:
    """Stats across every game, from one player's results."""
    if not results:
        return {}

    today = today or local_today()
    # Days are when results were played, not puzzle dates, so catching up on
    # archive puzzles in one sitting counts as one day.
    days = sorted({_local_day(r) for r in results})
    stats = {
        "days_played_total": len(days),
        "results_total": len(results),
        "games_played_total": len({r["game"] for r in results}),
        **_streaks(days, today, "streak_days"),
    }

    buckets = Counter(
        _time_of_day(r["played_at"]) for r in results if r.get("played_at")
    )
    buckets.pop(None, None)
    timed = sum(buckets.values())
    if timed:
        stats["favorite_time_of_day"] = buckets.most_common(1)[0][0]
        for name in ("morning", "afternoon", "evening", "night"):
            stats[f"played_{name}_pct"] = _pct(buckets[name], timed)
    return stats


def head_to_head(player: str, other: str, results: list[dict]) -> dict:
    """Wins, losses and ties between two players on the puzzles both played,
    by ``score`` (higher is better). Computed on read only: comparisons are
    never written to the stats table."""
    mine = {r["puzzle_date"]: r for r in results if r["player"] == player}
    theirs = {r["puzzle_date"]: r for r in results if r["player"] == other}

    record = {"wins": 0, "losses": 0, "ties": 0}
    puzzles = []
    for day in sorted(mine.keys() & theirs.keys()):
        a, b = _p(mine[day])["score"], _p(theirs[day])["score"]
        if a is None or b is None:
            continue
        outcome = "wins" if a > b else "losses" if a < b else "ties"
        record[outcome] += 1
        puzzles.append(
            {
                "puzzle_date": day,
                "puzzle": _p(mine[day])["puzzle"],
                player: _p(mine[day])["headline"],
                other: _p(theirs[day])["headline"],
                "result": outcome[:-1] if outcome != "losses" else "loss",
            }
        )
    return {"player": player, "opponent": other, "shared_puzzles": len(puzzles), **record, "puzzles": puzzles}


# --- Per game ---------------------------------------------------------------


def _wordle(results: list[dict]) -> dict:
    parsed = [_p(r) for r in results if _p(r).get("complete", True)]
    solved = [p for p in parsed if p["solved"]]
    stats = {
        "hard_mode_pct": _pct(sum(1 for p in parsed if p.get("hard_mode")), len(parsed)),
        "avg_guesses": _avg([p["guesses"] for p in solved]),
        # Finished losses only: an abandoned game isn't an X.
        "guesses_x_total": len(parsed) - len(solved),
    }
    counts = Counter(p["guesses"] for p in solved)
    for guesses in range(1, 7):
        stats[f"guesses_{guesses}_total"] = counts[guesses]

    for day, day_results in _by_weekday(results).items():
        stats[f"avg_guesses_{day}"] = _avg(
            [_p(r)["guesses"] for r in day_results if _p(r)["solved"]]
        )

    # Only NYT state has the guess words, and only a win reveals the answer.
    known = [
        len(set(p["answer"]) & set("".join(p["guess_words"][:2])))
        for p in solved
        if p.get("answer") and len(p.get("guess_words", [])) >= 2
    ]
    stats["avg_letters_known_after_2"] = _avg(known)
    return stats


def _connections(results: list[dict]) -> dict:
    # Finished puzzles only, so an abandoned one doesn't skew the averages.
    parsed = [_p(r) for r in results if _p(r).get("complete", True)]
    solved = [p for p in parsed if p["solved"]]
    stats = {
        "avg_mistakes": _avg([p["mistakes"] for p in parsed]),
        "perfect_total": sum(1 for p in solved if p["mistakes"] == 0),
        "purple_first_pct": _pct(sum(1 for p in solved if p["purple_first"]), len(solved)),
        "reverse_rainbow_pct": _pct(
            sum(1 for p in solved if p["reverse_rainbow"]), len(solved)
        ),
        "intended_order_pct": _pct(
            sum(1 for p in solved if p["order"] == list(CONNECTIONS_COLORS)), len(solved)
        ),
    }

    # Solve order vs. intended difficulty: where each color lands, on average.
    for color in CONNECTIONS_COLORS:
        stats[f"avg_solve_position_{color}"] = _avg(
            [p["order"].index(color) + 1 for p in solved]
        )

    # Which colors a wrong guess mixes together.
    mixups = Counter(
        "/".join(pair)
        for p in parsed
        for guess in p.get("guesses", [])
        if len(set(guess)) > 1
        for pair in combinations(
            sorted(set(guess), key=CONNECTIONS_COLORS.index), 2
        )
    )
    if mixups:
        pair, count = mixups.most_common(1)[0]
        stats["most_mixed_colors"] = pair
        stats["most_mixed_colors_total"] = count
    return stats


def _krillion(results: list[dict]) -> dict:
    parsed = [_p(r) for r in results]
    stats = _tier_totals(results, [name for name, _ in KRILLION_TIERS.values()])

    full = [p["round_scores"] for p in parsed if len(p.get("round_scores", [])) == 7]
    for position in range(7):
        stats[f"avg_round_{position + 1}"] = _avg([rounds[position] for rounds in full])
    return stats


def _perceptle(results: list[dict]) -> dict:
    stats = {}
    for test in PERCEPTLE_TESTS.values():
        scores = [_p(r)["tests"][test] for r in results if test in _p(r).get("tests", {})]
        stats[f"avg_{test}"] = _avg(scores)
    averages = {test: stats[f"avg_{test}"] for test in PERCEPTLE_TESTS.values() if stats[f"avg_{test}"] is not None}
    if averages:
        stats["best_test"] = max(averages, key=averages.get)
        stats["worst_test"] = min(averages, key=averages.get)

    grades = Counter(_p(r)["grade"] for r in results)
    stats["most_common_grade"] = grades.most_common(1)[0][0]
    return stats


def _tier_totals(results: list[dict], names) -> dict:
    tiers = Counter(tier for r in results for tier in _p(r).get("tiers", []))
    return {f"tier_{name}_total": tiers[name] for name in names}


def _pour(results: list[dict]) -> dict:
    return _tier_totals(results, POUR_TIERS.values())


def _chainle(results: list[dict]) -> dict:
    stats = _tier_totals(results, CHAINLE_TIERS.values())
    # Which kind of round goes best, by its color rank (red 1 to green 4).
    rank = {name: index for index, name in enumerate(CHAINLE_TIERS.values(), start=1)}
    for position, name in enumerate(CHAINLE_ROUNDS):
        stats[f"avg_tier_rank_{name}"] = _avg(
            [
                rank[tiers[position]]
                for r in results
                if len(tiers := _p(r).get("tiers", [])) == 5 and tiers[position] in rank
            ]
        )
    stats["avg_percentile"] = _avg([_p(r)["percentile"] for r in results if _p(r).get("percentile") is not None])
    return stats


def _poople(results: list[dict]) -> dict:
    parsed = [_p(r) for r in results if "over_par" in _p(r)]
    return {
        "avg_over_par": _avg([p["over_par"] for p in parsed]),
        "at_par_total": sum(1 for p in parsed if p["over_par"] == 0),
        "at_par_pct": _pct(sum(1 for p in parsed if p["over_par"] == 0), len(parsed)),
    }


def _freehand(results: list[dict]) -> dict:
    return {
        f"avg_{name}": _avg([_p(r)["round_scores"][name] for r in results if name in _p(r).get("round_scores", {})])
        for name in FREEHAND_ROUNDS
    }


def _vocalstim(results: list[dict]) -> dict:
    offsets = [abs(round_["offset_s"]) for r in results for round_ in _p(r).get("rounds", [])]
    return {"avg_cue_offset_s": _avg(offsets, places=2)}


def _hueman(results: list[dict]) -> dict:
    return {"best_level": max(_p(r)["level"] for r in results)}


def _tempotuner(results: list[dict]) -> dict:
    return {"avg_bpm_error": _avg([abs(_p(r)["bpm_error"]) for r in results])}


def _crossword(results: list[dict]) -> dict:
    solved = [r for r in results if _p(r)["solved"]]
    timed = [r for r in solved if not _p(r).get("time_suspect")]
    times = [_p(r)["time_s"] for r in timed]
    stats = {
        "suspect_time_total": len(solved) - len(timed),
        "clean_total": sum(1 for r in solved if _p(r)["clean"]),
        "clean_pct": _pct(sum(1 for r in solved if _p(r)["clean"]), len(solved)),
        "best_time_s": min(times) if times else None,
        "avg_time_s": _avg(times, places=0),
        "avg_time_s_recent": _avg(times[-RECENT:], places=0),
    }
    for day, day_results in _by_weekday(timed).items():
        day_times = [_p(r)["time_s"] for r in day_results]
        stats[f"best_time_s_{day}"] = min(day_times)
        stats[f"avg_time_s_{day}"] = _avg(day_times, places=0)
    return stats


_GAME_STATS = {
    "wordle": _wordle,
    "connections": _connections,
    "krillion": _krillion,
    "perceptle": _perceptle,
    "pour": _pour,
    "chainle": _chainle,
    "poople": _poople,
    "freehand": _freehand,
    "vocalstim": _vocalstim,
    "hueman": _hueman,
    "tempotuner": _tempotuner,
}


# --- Helpers ----------------------------------------------------------------


def _p(result: dict) -> dict:
    return result["parsed"]


def _by_weekday(results: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for result in results:
        day = WEEKDAYS[date.fromisoformat(result["puzzle_date"]).weekday()]
        groups.setdefault(day, []).append(result)
    return groups


def local_today() -> date:
    return datetime.now(LOCAL_TZ).date()


def _local_moment(played_at) -> datetime | None:
    """A played_at timestamp in local time: its own offset when it has one,
    LOCAL_TZ for UTC (NYT's) or naive ones."""
    try:
        moment = datetime.fromisoformat(played_at)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=LOCAL_TZ)
    if moment.utcoffset() == timedelta(0):
        return moment.astimezone(LOCAL_TZ)
    return moment


def _local_day(result: dict) -> str:
    moment = _local_moment(result.get("played_at"))
    return moment.date().isoformat() if moment else result["puzzle_date"]


def _is_loss(game: str, result: dict) -> bool:
    """A finished, failed puzzle. An unsolved crossword is never a loss (it can
    still be solved), and neither is an NYT game still in progress."""
    parsed = _p(result)
    if parsed["solved"] or game in CROSSWORDS:
        return False
    return parsed.get("complete", True)


def _win_streaks(game: str, results: list[dict], today: date) -> dict:
    """Current and longest runs of consecutive days solved. A loss or a
    missed day ends a run, and the current run counts only if it reaches today
    or yesterday."""
    outcomes = sorted(
        (date.fromisoformat(r["puzzle_date"]), _p(r)["solved"])
        for r in results
        if _p(r)["solved"] or _is_loss(game, r)
    )
    longest = run = 0
    previous = None
    for day, solved in outcomes:
        if not solved:
            run = 0
        elif previous and day - previous == timedelta(days=1) and run:
            run += 1
        else:
            run = 1
        longest = max(longest, run)
        previous = day
    current = run if previous and today - previous <= timedelta(days=1) else 0
    return {"current_win_streak": current, "max_win_streak": longest}


def _streaks(dates: list[str], today: date, name: str) -> dict:
    """Current and longest runs of consecutive dates. The current run counts
    only if it reaches today or yesterday, so a missed day ends it."""
    days = sorted({date.fromisoformat(d) for d in dates})
    longest = current = 0
    run = 0
    previous = None
    for day in days:
        run = run + 1 if previous and day - previous == timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day
    if previous and today - previous <= timedelta(days=1):
        current = run
    return {f"current_{name}": current, f"max_{name}": longest}


def _time_of_day(played_at: str) -> str | None:
    moment = _local_moment(played_at)
    if moment is None:
        return None
    name = TIMES_OF_DAY[0][0]
    for bucket, start in TIMES_OF_DAY:
        if moment.hour >= start:
            name = bucket
    return name


def _num(value) -> int | Decimal:
    value = Decimal(str(value))
    return int(value) if value == value.to_integral_value() else value


def _avg(values: list, places: int = 2) -> int | Decimal | None:
    values = [v for v in values if v is not None]
    if not values:
        return None
    mean = Decimal(sum(Decimal(str(v)) for v in values)) / len(values)
    rounded = mean.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return int(rounded) if places == 0 else rounded


def _pct(part: int, whole: int) -> int | None:
    if not whole:
        return None
    return int((Decimal(100) * part / whole).quantize(Decimal(1), rounding=ROUND_HALF_UP))
