import pytest
from common.games_parse import (
    GAME_SOURCES,
    GAMES,
    PUZZLE_ONE,
    GameParseError,
    date_for_puzzle,
    detect_game,
    parse,
    slim_source,
)

# What every entry in the copied game log should parse to: the game, the
# puzzle, and the fields that matter most for that game.
EXPECTED_LOG = [
    ("connections", "1235", {"solved": True, "mistakes": 0, "order": ["yellow", "green", "blue", "purple"]}),
    ("wordle", "1957", {"solved": True, "guesses": 6, "hard_mode": True}),
    ("krillion", "105", {"total": 410, "tiers": ["schooler", "deep_cut", "schooler", "rare", "rare", "deep_cut", "rare"]}),
    ("connections", "1236", {"mistakes": 0, "reverse_rainbow": True, "purple_first": True}),
    ("krillion", "106", {"total": 240, "round_scores": [30, 60, 30, 30, 30, 0, 60]}),
    ("connections", "1237", {"solved": True, "mistakes": 1, "order": ["yellow", "green", "purple", "blue"]}),
    ("wordle", "1959", {"guesses": 4, "hard_mode": True}),
    ("krillion", "107", {"total": 305}),
    ("chainle", "72", {"total": 3070, "percentile": 41, "squares": "🟧🟨🟨🟧🟨", "tiers": ["orange", "yellow", "yellow", "orange", "yellow"]}),
    ("krillion", "108", {"total": 160}),
    ("connections", "1241", {"mistakes": 0, "purple_first": False}),
    ("krillion", "111", {"total": 410}),
    ("connections", "1242", {"solved": True, "mistakes": 1}),
    ("krillion", "112", {"total": 240}),
    ("krillion", "116", {"total": 365}),
    ("connections", "1248", {"solved": False, "mistakes": 4, "order": ["green", "yellow"], "headline": "lost", "score": -1}),
    ("perceptle", "147", {"grade": "B", "score": 81, "categories": ["🔢", "🎯", "📐", "🥁", "✂️"], "category_scores": [87, 84, 98, 48, 88], "tests": {"count": 87, "track": 84, "angle": 98, "tempo": 48, "split": 88}}),
    ("pour", "72", {"total": 353, "squares": "⭐⭐⬛🟥🟧", "tiers": ["perfect", "perfect", "way_off", "rough", "not_bad"]}),
    ("truth_sweeper", "66", {"solved": True, "hearts": 2, "seconds": 352}),
    ("poople", "484", {"solved": True, "steps": 5, "par": 5, "over_par": 0, "score": 0}),
    ("krillion", "149", {"total": 385}),
    ("poople", "490", {"solved": True, "steps": 6, "par": 5, "over_par": 1, "headline": "6/5", "score": -1}),
    ("krillion", "155", {"total": 275}),
    ("krillion", "157", {"total": 300}),
    ("truth_sweeper", "74", {"hearts": 3, "seconds": 221, "headline": "3❤ 3:41"}),
    ("wordle", "2009", {"guesses": 4, "hard_mode": True}),
    ("connections", "1287", {"mistakes": 1, "order": ["green", "yellow", "purple", "blue"]}),
    ("perceptle", "155", {"grade": "C", "score": 62, "tests": {"count": 81, "track": 35, "angle": 75, "tempo": 21, "split": 99}}),
    ("vocalstim", "86", {"total": 2367, "percentile": 60, "rounds": [
        {"square": "🟨", "song": "’79 dance", "offset_s": 0.49},
        {"square": "🟩", "song": "’92 R&B", "offset_s": 0.3},
        {"square": "🟨", "song": "’00 alternative", "offset_s": 0.5},
    ]}),
    ("freehand", "353", {"total": 110, "top_pct": 22, "round_scores": {"counted": 20, "halved": 15, "mixed": 23, "dropped": 23, "timed": 29}}),
    ("hueman", "193", {"level": 15, "levels": 60, "seconds": 33, "top_pct": 6, "lives_lost_at": [12, 13, 16]}),
    ("tempotuner", "151", {"your_bpm": 143, "actual_bpm": 142, "bpm_error": 1, "score": 98}),
    ("dialed_time", "12-19", {"headline": "47.96/50", "squares": "🟨🟩🟩🟩🟩"}),
    ("dialed_sound", "12-19", {"headline": "44.89/50", "squares": "🟨🟨🟩🟨🟩"}),
    ("chainle", "122", {"total": 2671, "percentile": 20, "tiers": ["red", "yellow", "red", "yellow", "yellow"]}),
    ("pour", "80", {"total": 359, "tiers": ["perfect", "nice", "rough", "rough", "nice"]}),
]


def test_every_log_entry_parses_as_expected(game_log):
    assert len(game_log) == len(EXPECTED_LOG)

    for (timestamp, text), (game, puzzle, fields) in zip(game_log, EXPECTED_LOG):
        assert detect_game(text) == game, timestamp
        parsed = parse(game, "share_text", text)
        assert parsed["puzzle"] == puzzle, timestamp
        assert parsed["warnings"] == [], timestamp
        for key, value in fields.items():
            assert parsed[key] == value, (timestamp, key)


def test_puzzle_numbers_land_on_the_logged_date(game_log):
    """Every game with a known epoch maps its number to the day it was logged
    (all of these entries were logged the same day they were played)."""
    for timestamp, text in game_log:
        game = detect_game(text)
        parsed = parse(game, "share_text", text)
        if game in PUZZLE_ONE:
            assert parsed["puzzle_date"] == timestamp[:10], (timestamp, game)
        else:
            assert parsed["puzzle_date"] is None


def test_every_result_has_the_shared_fields(game_log):
    for _, text in game_log:
        parsed = parse(detect_game(text), "share_text", text)
        for key in ("puzzle", "puzzle_date", "solved", "headline", "score", "played_at", "warnings"):
            assert key in parsed


def test_backfill_rows_parse_like_share_text():
    assert parse("wordle", "backfill", "Wordle 750 3/6") == parse(
        "wordle", "share_text", "Wordle 750 3/6"
    )
    parsed = parse("wordle", "backfill", "Wordle 750 3/6")
    assert parsed["guesses"] == 3
    assert parsed["hard_mode"] is False
    assert parsed["puzzle_date"] == "2023-07-09"


def test_failed_wordle():
    parsed = parse("wordle", "share_text", "Wordle 1,000 X/6")
    assert parsed["solved"] is False
    assert parsed["guesses"] is None
    assert parsed["score"] == 0


def test_krillion_mismatch_is_a_warning_not_an_error():
    parsed = parse("krillion", "share_text", "Krillion #120 🦐\n400\n\n🐟🦑")
    assert parsed["total"] == 400
    assert parsed["warnings"]


def test_unknown_text_is_rejected():
    assert detect_game("just some text") is None
    with pytest.raises(GameParseError):
        parse("wordle", "share_text", "Connections\nPuzzle #1")
    with pytest.raises(GameParseError):
        parse("wordle", "share_text", "")


def test_unsupported_source_is_rejected():
    with pytest.raises(GameParseError):
        parse("pour", "nyt_state", {})
    with pytest.raises(GameParseError):
        parse("crossword_mini", "share_text", "Mini 0:45")
    with pytest.raises(GameParseError):
        parse("tetris", "share_text", "Tetris 1")


def test_every_game_has_sources():
    assert set(GAME_SOURCES) == set(GAMES)


def test_date_for_puzzle():
    assert date_for_puzzle("wordle", "1") == "2021-06-20"
    assert date_for_puzzle("connections", "1") == "2023-06-12"
    assert date_for_puzzle("pour", "72") == "2026-12-11"
    assert date_for_puzzle("hueman", "193") is None


# --- NYT state --------------------------------------------------------------


def test_wordle_state(nyt_states):
    parsed = parse("wordle", "nyt_state", nyt_states["wordle_2026_10_30"])
    assert parsed["puzzle"] == "1959"
    assert parsed["nyt_puzzle_id"] == "672"
    assert parsed["puzzle_date"] == "2026-10-30"
    assert parsed["solved"] is True
    assert parsed["guesses"] == 4
    assert parsed["hard_mode"] is True
    assert parsed["guess_words"] == ["slate", "slope", "slime", "slide"]
    assert parsed["answer"] == "slide"
    assert parsed["played_at"] == "2026-10-30T14:21:57Z"


def test_wordle_state_matches_its_share_text(nyt_states, game_log):
    """NYT's state and the share text for the same day agree, down to the
    colors worked out from the guess words."""
    share = next(text for _, text in game_log if text.startswith("Wordle 1,959"))
    from_share = parse("wordle", "share_text", share)
    from_state = parse("wordle", "nyt_state", nyt_states["wordle_2026_10_30"])

    for key in ("puzzle", "puzzle_date", "solved", "guesses", "hard_mode", "headline", "score"):
        assert from_state[key] == from_share[key], key
    assert from_state["rows"] == [row.replace("⬜", "⬛") for row in from_share["rows"]]


def test_wordle_colors_handle_repeated_letters():
    state = {
        "game": "wordleV2",
        "puzzle_id": "1",
        "print_date": "2026-01-01",
        "game_data": {"boardState": ["eerie", "theme"], "status": "WIN"},
    }
    assert parse("wordle", "nyt_state", state)["rows"] == ["🟨⬛⬛⬛🟩", "🟩🟩🟩🟩🟩"]


def test_connections_state_matches_its_share_text(nyt_states, game_log):
    share = next(text for _, text in game_log if "Puzzle #1248" in text)
    from_share = parse("connections", "share_text", share)
    from_state = parse("connections", "nyt_state", nyt_states["connections_2026_11_10"])

    for key in ("puzzle", "puzzle_date", "solved", "mistakes", "order", "guesses", "headline", "score"):
        assert from_state[key] == from_share[key], key
    assert from_state["nyt_puzzle_id"] == "1361"
    assert from_state["complete"] is True


def test_solved_crossword(nyt_states):
    parsed = parse("crossword_mini", "nyt_state", nyt_states["mini_2026_12_19"])
    assert parsed["solved"] is True
    assert parsed["time_s"] == 67
    assert parsed["headline"] == "1:07"
    assert parsed["score"] == -67
    assert parsed["clean"] is True
    assert parsed["star"] == "gold"
    assert parsed["puzzle"] == "24661"
    assert parsed["puzzle_date"] == "2026-12-19"
    assert parsed["played_at"] == "2026-12-19T15:47:28-07:00"

    midi = parse("crossword_midi", "nyt_state", nyt_states["midi_2026_12_09"])
    assert midi["headline"] == "15:28"


def test_unfinished_and_unstarted_crosswords(nyt_states):
    unfinished = parse("crossword_mini", "nyt_state", nyt_states["mini_2026_12_09_unfinished"])
    assert unfinished["solved"] is False
    assert unfinished["started"] is True
    assert unfinished["completion_pct"] == 31
    assert unfinished["score"] is None

    opened = parse("crossword_daily", "nyt_state", nyt_states["daily_2026_12_19_opened"])
    assert opened["started"] is False


def test_crossword_with_aid_isnt_clean(nyt_states):
    state = nyt_states["mini_2026_12_19"]
    state = {**state, "game_data": {**state["game_data"], "firstSolveUsedAid": True}}
    assert parse("crossword_mini", "nyt_state", state)["clean"] is False


def test_nyt_state_for_the_wrong_game_is_rejected(nyt_states):
    with pytest.raises(GameParseError):
        parse("connections", "nyt_state", nyt_states["wordle_2026_10_30"])
    with pytest.raises(GameParseError):
        parse("wordle", "nyt_state", "not an object")


def test_slim_source_drops_crossword_boards(nyt_states):
    state = nyt_states["mini_2026_12_19"]
    slim = slim_source("crossword_mini", "nyt_state", state)
    assert "cells" not in slim["game_data"]
    assert slim["game_data"]["firstSolve"] == 67
    assert "cells" in state["game_data"]  # the original is left alone

    wordle = nyt_states["wordle_2026_10_30"]
    assert slim_source("wordle", "nyt_state", wordle) is wordle


# --- Krillion localStorage --------------------------------------------------

# Synthetic: shaped after the issue's description of krillion:stats:v1, since
# no real export was available yet. Replace with a real one when it is.
# Shaped like a real krillion:stats:v1 history entry (Dec 20 export), with
# placeholder prompts and a fake receipt.
KRILLION_LOCAL = {
    "runId": "00000000-0000-0000-0000-000000000000",
    "dayNumber": 157,
    "score": 300,
    "tiers": ["schooler", "rare", "rare", "rare", "schooler", "schooler", "schooler"],
    "results": [
        {"promptId": f"p{i}", "promptText": f"p{i}", "rawAnswer": f"a{i}", "answer": f"a{i}",
         "tier": tier, "score": score, "receipt": "fake.receipt.token"}
        for i, (tier, score) in enumerate(
            [("schooler", 30), ("rare", 60), ("rare", 60), ("rare", 60), ("schooler", 30), ("schooler", 30), ("schooler", 30)],
            start=1,
        )
    ],
}


def test_krillion_local_matches_its_share_text(game_log):
    share = next(text for _, text in game_log if text.startswith("Krillion #157"))
    from_share = parse("krillion", "share_text", share)
    from_local = parse("krillion", "krillion_local", KRILLION_LOCAL)

    for key in ("puzzle", "puzzle_date", "total", "tiers", "round_scores", "score"):
        assert from_local[key] == from_share[key], key
    assert from_local["prompts"][0] == "p1"
    assert from_local["answers"][-1] == "a7"


def test_krillion_local_rejects_unknown_tiers():
    entry = {**KRILLION_LOCAL, "results": [{"tier": "shark"}]}
    with pytest.raises(GameParseError):
        parse("krillion", "krillion_local", entry)


# --- Review fixes -----------------------------------------------------------


def test_truth_sweeper_unsolved_case_isnt_solved():
    parsed = parse("truth_sweeper", "share_text", "Truth Sweeper #70 · case unsolved · 🖤🖤🖤 · 9:59")
    assert parsed["solved"] is False
    assert parsed["headline"] == "unsolved"
    assert parsed["score"] == 0


def test_only_plain_iso_dates_count():
    from common.games_parse import is_iso_date

    assert is_iso_date("2026-12-11")
    for value in ("20261211", "2026-W50-5", "2026-12-1", "2026-02-30", None, 20261211):
        assert not is_iso_date(value), value


@pytest.mark.parametrize(
    "game,source,raw",
    [
        ("wordle", "nyt_state", {"game": "wordleV2", "print_date": "2026-01-01", "game_data": {"boardState": [12345], "status": "WIN"}}),
        ("crossword_mini", "nyt_state", {"game": "crossword_mini", "print_date": "2026-01-01", "game_data": {"firstSolve": "fast"}}),
        ("connections", "nyt_state", {"game": "connections", "print_date": "2026-01-01", "game_data": {"guesses": [{"cards": "x"}]}}),
        ("krillion", "krillion_local", {"dayNumber": 1, "results": [{"tier": "schooler", "score": "lots"}]}),
        ("wordle", [], "Wordle 1 3/6"),
    ],
)
def test_malformed_payloads_are_parse_errors(game, source, raw):
    with pytest.raises(GameParseError):
        parse(game, source, raw)


def test_krillion_local_date_comes_from_the_number():
    parsed = parse("krillion", "krillion_local", {**KRILLION_LOCAL, "date": "2026-12-20"})
    assert parsed["puzzle_date"] == "2026-12-19"
    assert any("2026-12-20" in w for w in parsed["warnings"])


def test_dropped_games_and_single_freehand_rounds_arent_parsed():
    assert detect_game("Size It Up #124\nScore: 220/500") is None
    assert detect_game("Plain #55 ✈️ 1,017 m\n🟥🟧🟥🟧🟥🟥🟥") is None
    # One round's share can't stand in for the day's summary.
    assert detect_game("timed No.353 · Classic\n🎯🎯🟢\n29/30\nhttps://freehand.fun/timed") is None


def test_krillion_local_takes_official_tier_names():
    for spelling in ("deepcut", "Deep Cut", "deep_cut", "🏮"):
        rounds = [{"promptText": f"p{i}", "answer": "a", "tier": spelling} for i in range(7)]
        parsed = parse("krillion", "krillion_local", {"dayNumber": 157, "results": rounds})
        assert parsed["tiers"] == ["deep_cut"] * 7, spelling
        assert parsed["total"] == 595


def test_krillion_export_splits_by_day_and_drops_receipts():
    import json
    from common.games_parse import krillion_entries

    export = {"history": {"2026-12-19": KRILLION_LOCAL}, "gamesPlayed": 1}
    for given in (export, json.dumps(export)):
        (entry,) = krillion_entries(given)
        assert entry["date"] == "2026-12-19"
        assert parse("krillion", "krillion_local", entry)["warnings"] == []

    stored = slim_source("krillion", "krillion_local", KRILLION_LOCAL)
    assert "runId" not in stored
    assert all("receipt" not in r for r in stored["results"])
    assert stored["results"][0]["promptText"] == "p1"

    with pytest.raises(GameParseError):
        krillion_entries({"gamesPlayed": 0})


@pytest.mark.parametrize(
    "text",
    [
        "Time Daily — Dex 19\n47.96/50 🟨🟩🟩🟩🟩",
        "Time Daily — Dec 19\n47..96/50 🟨🟩🟩🟩🟩",
        "Sound Daily — Dec 45\n44.89/50",
    ],
)
def test_malformed_new_game_shares_are_parse_errors_not_crashes(text):
    game = detect_game(text)
    if game is not None:
        with pytest.raises(GameParseError):
            parse(game, "share_text", text)
    with pytest.raises(GameParseError):
        parse("dialed_time" if "Time" in text else "dialed_sound" if "Sound" in text else "vocalstim", "share_text", text)


def test_a_garbled_vocalstim_song_line_is_a_warning():
    parsed = parse("vocalstim", "share_text", "vocalstim #86 · cue the vocals\n🟨 ’79 dance · 0..49s late\n🎤 2,367 pts")
    assert parsed["rounds"] == []
    assert parsed["warnings"] == ["1 song line(s) not understood"]


def test_a_crossword_with_first_solve_zero_is_unsolved(nyt_states):
    state = nyt_states["mini_2026_12_09_unfinished"]
    zeroed = {**state, "game_data": {**state["game_data"], "firstSolve": 0}}
    parsed = parse("crossword_mini", "nyt_state", zeroed)
    assert parsed["solved"] is False
    assert parsed["headline"] == "unsolved"
