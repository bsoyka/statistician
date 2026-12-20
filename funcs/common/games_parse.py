"""Parsers for daily puzzle game results.

Every result is stored raw and parsed from that raw payload, so a parser fix
re-parses history instead of needing a re-import. Bump PARSER_VERSION whenever
a parser's output changes; recompute re-parses anything stored with an older
version.

Each parsed result carries a few shared fields, plus game-specific ones:

- ``puzzle``: the game's own puzzle number as a string (NYT's id for
  crosswords, which have no public number)
- ``puzzle_date``: when the puzzle number pins it down, else None
- ``solved``: whether the puzzle was finished successfully
- ``headline``: the value you'd quote, e.g. ``4`` guesses or ``"1:07"``
- ``score``: a number where higher is always better, so stats can treat every
  game the same way (guess counts and times are inverted for that), or None
  when the result has no score (an unsolved crossword)
- ``played_at``: an ISO 8601 timestamp when the source has one
- ``warnings``: anything odd the parser noticed but didn't reject

Ported from the vault prototype (``_Meta/Scripts/games.py``). Stdlib only.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

PARSER_VERSION = 4
# 2: Perceptle category emoji.
# 3: official tier names (Krillion, Pour, Chainle, Perceptle), Poople par.
# 4: crossword times too fast to be real are flagged and left unscored.

GAMES = (
    "wordle",
    "connections",
    "krillion",
    "crossword_mini",
    "crossword_midi",
    "crossword_daily",
    "perceptle",
    "chainle",
    "pour",
    "truth_sweeper",
    "poople",
    "freehand",
    "vocalstim",
    "hueman",
    "tempotuner",
    "dialed_time",
    "dialed_sound",
)

CROSSWORDS = ("crossword_mini", "crossword_midi", "crossword_daily")

# Solve times faster than these can't be real (a Mini's record is around
# 10 s), so they're kept as solves but left out of times and scores. NYT
# records them anyway, e.g. when another device had already filled the grid.
MIN_PLAUSIBLE_TIME_S = {"crossword_mini": 8, "crossword_midi": 20, "crossword_daily": 60}

# Games that can be won or lost. The rest are scored without a pass/fail, so
# win rates and win streaks would just repeat play counts; stats skip them.
WIN_LOSS_GAMES = ("wordle", "connections", "truth_sweeper", *CROSSWORDS)

# Higher is richer. The best source a result has is the one it's parsed from.
SOURCE_RANK = {"nyt_state": 4, "krillion_local": 3, "share_text": 2, "backfill": 1}
SOURCES = tuple(SOURCE_RANK)

# Which sources each game can be parsed from. backfill is share text that was
# typed up after the fact (e.g. "Wordle 750 3/6"), so it parses the same way.
GAME_SOURCES = {
    game: ("share_text", "backfill") for game in GAMES if game not in CROSSWORDS
}
GAME_SOURCES["wordle"] += ("nyt_state",)
GAME_SOURCES["connections"] += ("nyt_state",)
GAME_SOURCES["krillion"] += ("krillion_local",)
for _crossword in CROSSWORDS:
    GAME_SOURCES[_crossword] = ("nyt_state",)

# The NYT state API's name for each game.
NYT_GAME_NAMES = {
    "wordle": "wordleV2",
    "connections": "connections",
    "crossword_mini": "crossword_mini",
    "crossword_midi": "crossword_midi",
    "crossword_daily": "crossword_daily",
}

# Puzzle #1's date, for games whose number pins down the date. Wordle and
# Connections are NYT's; the rest were checked against at least two dated log
# entries. Other games' dates come from when the result was logged.
PUZZLE_ONE = {
    "wordle": date(2021, 6, 20),
    "connections": date(2023, 6, 12),
    "krillion": date(2026, 7, 16),
    "truth_sweeper": date(2026, 10, 7),
    "poople": date(2025, 8, 15),
    # Each checked against two logged puzzles.
    "chainle": date(2026, 8, 20),  # #72 = 2026-10-30, #122 = 2026-12-19
    "pour": date(2026, 10, 1),  # #72 = 2026-12-11, #80 = 2026-12-19
    "perceptle": date(2026, 7, 18),  # #147 = 2026-12-11, #155 = 2026-12-19
}

# Krillion's own tier names, by how rare an answer is.
KRILLION_TIERS = {
    "🌟": ("one_in_a_krillion", 100),
    "🏮": ("deep_cut", 85),
    "🦑": ("rare", 60),
    "🐟": ("schooler", 30),
    "🤡": ("too_clever", 15),
    "🫧": ("plankton", 10),
    "⬛": ("miss", 0),
}
# Tier names with everything but letters dropped, as Krillion's export
# writes them ("deepcut", "oneinakrillion").
_KRILLION_BY_KEY = {
    re.sub(r"[^a-z]", "", name): (name, points) for name, points in KRILLION_TIERS.values()
}

# Pour's verdict bands, per pour (out of 100). 🟩 for "sharp eye" is inferred:
# it hasn't shown up in a share yet.
POUR_TIERS = {
    "⭐": "perfect",  # 98+
    "🟩": "sharp_eye",  # 90+
    "🟨": "nice",  # 80+
    "🟧": "not_bad",  # 60+
    "🟥": "rough",  # 35+
    "⬛": "way_off",  # under 35
}

# Chainle colors each round (up to 1,000 points) from weak to strong. Seen so
# far: 🟥 111-246, 🟨 641-881; exact cutoffs aren't published.
CHAINLE_TIERS = {"🟥": "red", "🟧": "orange", "🟨": "yellow", "🟩": "green"}
# Rounds 1-3 link two words, round 4 links three, round 5 is a near-synonym.
CHAINLE_ROUNDS = ("pair_1", "pair_2", "pair_3", "triple", "synonym")

# Perceptle's five tests, always in this order.
PERCEPTLE_TESTS = {"🔢": "count", "🎯": "track", "📐": "angle", "🥁": "tempo", "✂️": "split"}

FREEHAND_ROUNDS = ("counted", "halved", "mixed", "dropped", "timed")
_KRILLION_RE = re.compile("|".join(KRILLION_TIERS))

CONNECTIONS_COLORS = ("yellow", "green", "blue", "purple")  # NYT levels 0-3
_CONNECTIONS_EMOJI = {"🟨": "yellow", "🟩": "green", "🟦": "blue", "🟪": "purple"}

_SQUARE = re.compile(r"[🟥🟧🟨🟩🟦🟪🟫⬛⬜⭐]")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_WORDLE_EMOJI = {"⬛": "absent", "⬜": "absent", "🟨": "present", "🟩": "correct"}


class GameParseError(ValueError):
    """The raw payload isn't a result this parser understands."""


# What a malformed payload raises from inside a parser (decimal's
# InvalidOperation is an ArithmeticError).
_MALFORMED = (AttributeError, ArithmeticError, IndexError, KeyError, TypeError, ValueError)


def parse(game: str, source: str, raw) -> dict:
    """Parse one raw result. Raises GameParseError if it can't be parsed."""
    if not isinstance(game, str) or game not in GAMES:
        raise GameParseError(f"unknown game {game!r}")
    if not isinstance(source, str) or source not in GAME_SOURCES[game]:
        raise GameParseError(
            f"{game} can't be parsed from {source!r} "
            f"(supported: {', '.join(GAME_SOURCES[game])})"
        )

    try:
        if source == "nyt_state":
            if not isinstance(raw, dict):
                raise GameParseError("nyt_state must be an object")
            parsed = _parse_nyt_state(game, raw)
        elif source == "krillion_local":
            if not isinstance(raw, dict):
                raise GameParseError("krillion_local must be an object")
            parsed = _krillion_local(raw)
        else:
            if not isinstance(raw, str) or not raw.strip():
                raise GameParseError(f"{source} must be a non-empty string")
            parsed = _SHARE_PARSERS[game](raw.strip())
    except GameParseError:
        raise
    except _MALFORMED as error:
        # Malformed payloads (a number where a word belongs, and so on) are
        # the caller's problem to fix, not a crash.
        raise GameParseError(f"malformed {source} for {game}: {error}") from error

    parsed.setdefault("puzzle_date", date_for_puzzle(game, parsed["puzzle"]))
    parsed.setdefault("played_at", None)
    parsed.setdefault("warnings", [])
    return parsed


def detect_game(text: str) -> str | None:
    """The game a piece of share text is from, or None if no parser takes it."""
    for game, parser in _SHARE_PARSERS.items():
        try:
            parser(text.strip())
        except (GameParseError, *_MALFORMED):
            continue
        return game
    return None


def date_for_puzzle(game: str, puzzle: str) -> str | None:
    epoch = PUZZLE_ONE.get(game)
    if epoch is None or not str(puzzle).isdigit():
        return None
    return (epoch + timedelta(days=int(puzzle) - 1)).isoformat()


def slim_source(game: str, source: str, raw):
    """The copy of `raw` worth storing: crossword boards are dropped, since
    they're large and every stat uses only the timing and aid fields, and
    Krillion's per-round receipts and run id are dropped too."""
    if source == "nyt_state" and game in CROSSWORDS and isinstance(raw, dict):
        game_data = {
            key: value
            for key, value in (raw.get("game_data") or {}).items()
            if key not in ("cells", "board")
        }
        return {**raw, "game_data": game_data}
    if source == "krillion_local" and isinstance(raw, dict):
        # Each round's receipt is a signed token carrying Krillion's player
        # id, and runId identifies the device's run: neither is kept.
        rounds = [
            {key: value for key, value in round_.items() if key != "receipt"}
            if isinstance(round_, dict)
            else round_
            for round_ in raw.get("results") or []
        ]
        return {**{k: v for k, v in raw.items() if k != "runId"}, "results": rounds}
    return raw


def _num(text: str) -> int:
    return int(text.replace(",", ""))


def _square_rows(text: str, width: int) -> list[str]:
    return [
        "".join(_SQUARE.findall(line))
        for line in text.splitlines()
        if len(_SQUARE.findall(line)) == width
    ]


def _require(match, game: str):
    if not match:
        raise GameParseError(f"not {game} share text")
    return match


# --- Share text -------------------------------------------------------------


def _wordle(text: str) -> dict:
    m = _require(re.search(r"Wordle ([\d,]+) ([1-6X])/6(\*?)", text), "Wordle")
    guesses = None if m[2] == "X" else int(m[2])
    rows = _square_rows(text, 5)
    return {
        "puzzle": str(_num(m[1])),
        "solved": guesses is not None,
        "guesses": guesses,
        "hard_mode": bool(m[3]),
        "rows": rows,
        "headline": guesses if guesses else "X",
        "score": 7 - (guesses or 7),
    }


def _connections(text: str) -> dict:
    m = _require(
        "Connections" in text and re.search(r"Puzzle #([\d,]+)", text), "Connections"
    )
    guesses = [
        [_CONNECTIONS_EMOJI[c] for c in row]
        for row in _square_rows(text, 4)
        if all(c in _CONNECTIONS_EMOJI for c in row)
    ]
    if not guesses:
        raise GameParseError("Connections share text has no guess rows")
    return {"puzzle": str(_num(m[1])), **_connections_summary(guesses)}


def _connections_summary(guesses: list[list[str]], mistakes: int | None = None) -> dict:
    order = [row[0] for row in guesses if len(set(row)) == 1]
    if mistakes is None:
        mistakes = len(guesses) - len(order)
    solved = len(order) == 4
    return {
        "solved": solved,
        "mistakes": mistakes,
        "order": order,
        "guesses": guesses,
        "purple_first": solved and order[0] == "purple",
        "reverse_rainbow": solved and order == list(reversed(CONNECTIONS_COLORS)),
        "headline": mistakes if solved else "lost",
        "score": 4 - mistakes if solved else -1,
    }


def _krillion(text: str) -> dict:
    m = _require(re.search(r"Krillion #([\d,]+)\D*?\n\s*([\d,]+)", text), "Krillion")
    line = next(
        (
            line
            for line in text.splitlines()
            if _KRILLION_RE.search(line) and not line.startswith("Krillion")
        ),
        "",
    )
    tiers = [KRILLION_TIERS[c] for c in _KRILLION_RE.findall(line)]
    return _krillion_summary(
        puzzle=str(_num(m[1])),
        total=_num(m[2]),
        tiers=[name for name, _ in tiers],
        round_scores=[points for _, points in tiers],
    )


def _krillion_summary(
    puzzle: str, total: int, tiers: list[str], round_scores: list[int], **extra
) -> dict:
    warnings = []
    if len(tiers) != 7 or sum(round_scores) != total:
        warnings.append(
            f"rounds sum to {sum(round_scores)} vs total {total} ({len(tiers)} rounds)"
        )
    return {
        "puzzle": puzzle,
        "solved": True,
        "total": total,
        "tiers": tiers,
        "round_scores": round_scores,
        **extra,
        "headline": total,
        "score": total,
        "warnings": warnings,
    }


def _chainle(text: str) -> dict:
    m = _require(re.search(r"Chainle #([\d,]+) · ([\d,]+)", text), "Chainle")
    percentile = re.search(r"Beat (\d+)% of players", text)
    rows = _square_rows(text, 5)
    total = _num(m[2])
    squares = rows[0] if rows else ""
    return {
        "puzzle": str(_num(m[1])),
        "solved": True,
        "total": total,
        "percentile": int(percentile[1]) if percentile else None,
        "squares": squares,
        "tiers": [CHAINLE_TIERS.get(square) for square in squares],
        "headline": total,
        "score": total,
    }


def _perceptle(text: str) -> dict:
    m = _require(
        re.search(r"Perceptle #([\d,]+)\D*?- ([SA-F][+-]?) \((\d+)\)", text), "Perceptle"
    )
    lines = text.splitlines()
    # The second line is one emoji and number per category, e.g. "🔢 87  🎯 84".
    pairs = re.findall(r"([^\d\s]+)\s*(\d+)", lines[1]) if len(lines) > 1 else []
    score = int(m[3])
    return {
        "puzzle": str(_num(m[1])),
        "solved": True,
        "grade": m[2],
        "categories": [emoji for emoji, _ in pairs],
        "category_scores": [int(value) for _, value in pairs],
        "tests": {
            PERCEPTLE_TESTS.get(emoji, emoji): int(value) for emoji, value in pairs
        },
        "headline": f"{m[2]} ({score})",
        "score": score,
    }


def _pour(text: str) -> dict:
    m = _require(re.search(r"Pour #([\d,]+) · ([\d,]+)/500", text), "Pour")
    rows = _square_rows(text, 5)
    total = _num(m[2])
    squares = rows[0] if rows else ""
    return {
        "puzzle": str(_num(m[1])),
        "solved": True,
        "total": total,
        "squares": squares,
        "tiers": [POUR_TIERS.get(square) for square in squares],
        "headline": total,
        "score": total,
    }


def _truth_sweeper(text: str) -> dict:
    m = _require(
        re.search(r"Truth Sweeper #([\d,]+) · ([^·]+?) · ([^·]+?) · (\d+):(\d\d)", text),
        "Truth Sweeper",
    )
    # Hearts are lives left (three strikes and the case goes unsolved). The
    # game ranks by time, which is kept too, but score is lives so a clean
    # solve beats a fast, sloppy one.
    hearts = m[3].count("❤")
    status = m[2].strip().lower()
    solved = re.search(r"\bsolved\b", status) is not None and "unsolved" not in status
    return {
        "puzzle": str(_num(m[1])),
        "solved": solved,
        "hearts": hearts,
        "seconds": int(m[4]) * 60 + int(m[5]),
        "headline": f"{hearts}❤ {m[4]}:{m[5]}" if solved else "unsolved",
        "score": hearts if solved else 0,
    }


def _poople(text: str) -> dict:
    """A word ladder to POOP. "6/5" is 6 steps against a par (shortest
    route) of 5. There's no way to lose, only to take extra steps."""
    m = _require(re.search(r"Poople #([\d,]+) (\d+)/(\d+)", text), "Poople")
    steps, par = int(m[2]), int(m[3])
    return {
        "puzzle": str(_num(m[1])),
        "solved": True,
        "steps": steps,
        "par": par,
        "over_par": steps - par,
        "headline": f"{steps}/{par}",
        "score": par - steps,
    }


def _freehand(text: str) -> dict:
    """The daily summary. A single round's share is rejected, so it can't
    stand in for the day: log the summary instead."""
    m = _require(re.search(r"freehand\.fun No\.([\d,]+)", text), "freehand")
    total = _require(re.search(r"([\d,]+)/150", text), "freehand")
    rounds = {
        name: int(score)
        for score, name in re.findall(r"(\d+) (" + "|".join(FREEHAND_ROUNDS) + r")\b", text)
    }
    top = re.search(r"Top (\d+)%", text)
    warnings = []
    if sum(rounds.values()) != _num(total[1]):
        warnings.append(f"rounds sum to {sum(rounds.values())} vs total {total[1]}")
    return {
        "puzzle": str(_num(m[1])),
        "solved": True,
        "total": _num(total[1]),
        "round_scores": rounds,
        "top_pct": int(top[1]) if top else None,
        "headline": f"{_num(total[1])}/150",
        "score": _num(total[1]),
        "warnings": warnings,
    }


def _vocalstim(text: str) -> dict:
    m = _require(re.search(r"vocalstim #([\d,]+)", text), "vocalstim")
    points = _require(re.search(r"([\d,]+) pts", text), "vocalstim")
    better = re.search(r"better than (\d+)%", text)
    # One line per song: a square, the era and genre, and how far off the cue was.
    rounds = [
        {"square": square, "song": song.strip(), "offset_s": float(secs) * (1 if way == "late" else -1)}
        for square, song, secs, way in re.findall(
            r"^(\S+) (.+?) · (\d+(?:\.\d+)?)s (late|early)$", text, re.MULTILINE
        )
    ]
    cues = len(re.findall(r"s (?:late|early)$", text, re.MULTILINE))
    return {
        "puzzle": str(_num(m[1])),
        "solved": True,
        "total": _num(points[1]),
        "percentile": int(better[1]) if better else None,
        "rounds": rounds,
        "warnings": [f"{cues - len(rounds)} song line(s) not understood"] if cues != len(rounds) else [],
        "headline": f"{_num(points[1]):,} pts",
        "score": _num(points[1]),
    }


def _hueman(text: str) -> dict:
    m = _require(re.search(r"HUEMAN #([\d,]+)", text), "HUEMAN")
    level = _require(re.search(r"Level (\d+) of (\d+) · (\d+):(\d\d)", text), "HUEMAN")
    top = re.search(r"Top (\d+)%", text)
    lost = re.search(r"lives lost at levels? ([\d, and]+)", text)
    return {
        "puzzle": str(_num(m[1])),
        "solved": True,
        "level": int(level[1]),
        "levels": int(level[2]),
        "seconds": int(level[3]) * 60 + int(level[4]),
        "top_pct": int(top[1]) if top else None,
        "lives_lost_at": [int(n) for n in re.findall(r"\d+", lost[1])] if lost else [],
        "headline": f"level {level[1]}",
        "score": int(level[1]),
    }


def _tempotuner(text: str) -> dict:
    """TempoTuner only shares an image, so this reads the typed-up summary
    logged from it: number, song, your BPM vs. actual, and score."""
    m = _require(re.search(r"TempoTuner Daily #([\d,]+)", text), "TempoTuner")
    bpm = _require(re.search(r"(\d+) you · (\d+) actual BPM", text), "TempoTuner")
    score = _require(re.search(r"(\d+)/100", text), "TempoTuner")
    lines = text.splitlines()
    return {
        "puzzle": str(_num(m[1])),
        "solved": True,
        "song": lines[1].strip() if len(lines) > 1 else None,
        "your_bpm": int(bpm[1]),
        "actual_bpm": int(bpm[2]),
        "bpm_error": int(bpm[1]) - int(bpm[2]),
        "headline": f"{score[1]}/100",
        "score": int(score[1]),
    }


def _dialed(kind: str):
    def parser(text: str) -> dict:
        m = _require(re.search(rf"{kind} Daily — ([A-Z][a-z]{{2}}) (\d{{1,2}})\b", text), f"dialed {kind}")
        _require(m[1].lower() in _MONTHS, f"dialed {kind}")
        score = _require(re.search(r"(?<![\d.])(\d+(?:\.\d+)?)/50 ?(\S*)", text), f"dialed {kind}")
        month, day = _MONTHS.index(m[1].lower()) + 1, int(m[2])
        _require(1 <= day <= 31, f"dialed {kind}")
        total = Decimal(score[1])
        return {
            # No puzzle number and no year: prepare_record() takes the year
            # from the supplied date, so a late log still lands on the share's day.
            "puzzle": f"{month:02d}-{day:02d}",
            "month_day": [month, day],
            "solved": True,
            "total": total,
            "squares": "".join(_SQUARE.findall(score[2])),
            "headline": f"{score[1]}/50",
            "score": total,
        }

    return parser


# Order matters for detect_game(): the first parser that accepts text wins.
_SHARE_PARSERS = {
    "wordle": _wordle,
    "connections": _connections,
    "krillion": _krillion,
    "chainle": _chainle,
    "perceptle": _perceptle,
    "pour": _pour,
    "truth_sweeper": _truth_sweeper,
    "poople": _poople,
    "freehand": _freehand,
    "vocalstim": _vocalstim,
    "hueman": _hueman,
    "tempotuner": _tempotuner,
    "dialed_time": _dialed("Time"),
    "dialed_sound": _dialed("Sound"),
}


# --- NYT state --------------------------------------------------------------


def _parse_nyt_state(game: str, state: dict) -> dict:
    expected = NYT_GAME_NAMES[game]
    if state.get("game") != expected:
        raise GameParseError(f"nyt_state is for {state.get('game')!r}, not {expected!r}")

    game_data = state.get("game_data")
    print_date = state.get("print_date")
    if not isinstance(game_data, dict) or not is_iso_date(print_date):
        raise GameParseError("nyt_state needs game_data and a print_date")

    played_at = _from_epoch(state.get("timestamp"))
    nyt_id = str(state.get("puzzle_id", ""))

    if game == "wordle":
        parsed = _wordle_state(game_data, print_date)
    elif game == "connections":
        parsed = _connections_state(game_data, print_date)
    else:
        parsed = _crossword_state(game, game_data, nyt_id)
        played_at = _iso(game_data.get("firstSolveDate")) or played_at

    return {
        **parsed,
        "nyt_puzzle_id": nyt_id,
        "puzzle_date": print_date,
        "played_at": played_at,
    }


def _wordle_state(game_data: dict, print_date: str) -> dict:
    words = [word.lower() for word in game_data.get("boardState") or [] if word]
    status = game_data.get("status")
    solved = status == "WIN"
    guesses = len(words) if solved else None
    # A win's last guess is the answer, which is enough to color every row.
    rows = [_wordle_row(word, words[-1]) for word in words] if solved else []
    number = (date.fromisoformat(print_date) - PUZZLE_ONE["wordle"]).days + 1
    return {
        "puzzle": str(number),
        "solved": solved,
        "complete": status in ("WIN", "FAIL"),
        "guesses": guesses,
        "hard_mode": bool(game_data.get("hardMode")),
        "guess_words": words,
        "answer": words[-1] if solved else None,
        "rows": rows,
        "headline": guesses if solved else "X",
        "score": 7 - (guesses or 7),
    }


def _wordle_row(guess: str, answer: str) -> str:
    """Share-style squares for one guess, with Wordle's duplicate-letter rules."""
    result = ["⬛"] * 5
    remaining: dict[str, int] = {}
    for i, (g, a) in enumerate(zip(guess, answer)):
        if g == a:
            result[i] = "🟩"
        else:
            remaining[a] = remaining.get(a, 0) + 1
    for i, g in enumerate(guess):
        if result[i] != "🟩" and remaining.get(g):
            result[i] = "🟨"
            remaining[g] -= 1
    return "".join(result)


def _connections_state(game_data: dict, print_date: str) -> dict:
    try:
        guesses = [
            [CONNECTIONS_COLORS[int(card["level"])] for card in guess["cards"]]
            for guess in game_data.get("guesses") or []
        ]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise GameParseError(f"unreadable Connections guesses: {error}") from error

    number = (date.fromisoformat(print_date) - PUZZLE_ONE["connections"]).days + 1
    summary = _connections_summary(guesses, mistakes=game_data.get("mistakes"))
    return {
        "puzzle": str(number),
        **summary,
        "solved": bool(game_data.get("puzzleWon")),
        "complete": bool(game_data.get("puzzleComplete")),
    }


def _crossword_state(game: str, game_data: dict, nyt_id: str) -> dict:
    # NYT keeps firstSolve at 0 until the puzzle is solved, so only a
    # positive time means solved.
    seconds = game_data.get("firstSolve")
    solved = bool(seconds) and seconds > 0
    used_aid = bool(game_data.get("firstSolveUsedAid"))
    revealed = bool(game_data.get("firstSolveRevealedOrReset"))
    completion = game_data.get("completionFraction") or 0
    suspect = solved and seconds < MIN_PLAUSIBLE_TIME_S[game]
    return {
        "puzzle": nyt_id,
        "solved": solved,
        "started": bool(completion) or bool(game_data.get("playTimeSeconds")),
        "completion_pct": round(float(completion) * 100),
        "time_s": int(seconds) if solved else None,
        "play_time_s": int(game_data.get("playTimeSeconds") or 0),
        "used_aid": used_aid,
        "revealed_or_reset": revealed,
        "clean": solved and not used_aid and not revealed,
        "star": game_data.get("star") or None,
        "time_suspect": suspect,
        "headline": (_clock(int(seconds)) + (" (suspect)" if suspect else "")) if solved else "unsolved",
        "score": -int(seconds) if solved and not suspect else None,
    }


# --- Krillion localStorage --------------------------------------------------


def krillion_entries(export) -> list[dict]:
    """Split Krillion's ``krillion:stats:v1`` localStorage value into one
    entry per day, each with its ``date``. Takes the parsed object or its
    JSON text."""
    if isinstance(export, str):
        export = json.loads(export)
    history = export.get("history") if isinstance(export, dict) else None
    if not isinstance(history, dict):
        raise GameParseError("a Krillion export needs a history object")
    return [{**entry, "date": day} for day, entry in sorted(history.items())]


def _krillion_local(entry: dict) -> dict:
    """One day's entry from Krillion's ``krillion:stats:v1`` localStorage:
    ``dayNumber``, ``score``, and ``results`` with each round's prompt,
    answer, tier and score (checked against a real export, 2026-12-20)."""
    puzzle = entry.get("dayNumber")
    rounds = entry.get("results")
    if puzzle is None or not isinstance(rounds, list) or not rounds:
        raise GameParseError("a Krillion entry needs dayNumber and results")

    tiers, scores, prompts, answers = [], [], [], []
    for round_ in rounds:
        if not isinstance(round_, dict):
            raise GameParseError("each Krillion round must be an object")
        tier = round_.get("tier")
        # Krillion writes tiers squashed ("deepcut"), but take any spelling.
        name, points = KRILLION_TIERS.get(tier) or _KRILLION_BY_KEY.get(
            re.sub(r"[^a-z]", "", str(tier).lower()), (None, None)
        )
        score = round_.get("score", points)
        if name is None or score is None:
            raise GameParseError(f"unknown Krillion tier {tier!r}")
        tiers.append(name)
        scores.append(int(score))
        prompts.append(round_.get("promptText"))
        answers.append(round_.get("answer"))

    parsed = _krillion_summary(
        puzzle=str(int(puzzle)),
        total=int(entry.get("score", sum(scores))),
        tiers=tiers,
        round_scores=scores,
        prompts=prompts,
        answers=answers,
    )
    derived = date_for_puzzle("krillion", parsed["puzzle"])
    if is_iso_date(entry.get("date")) and entry["date"] != derived:
        parsed["warnings"].append(
            f"entry date {entry['date']} ignored: puzzle {parsed['puzzle']} is {derived}"
        )
    return parsed


# --- Helpers ----------------------------------------------------------------


def is_iso_date(value) -> bool:
    """True only for YYYY-MM-DD. date.fromisoformat also takes compact and
    ISO week forms (20261211, 2026-W50-5), which would make different storage
    keys for the same day."""
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _from_epoch(value) -> str | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return (
        datetime.fromtimestamp(int(value), timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _iso(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _clock(seconds: int) -> str:
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"
