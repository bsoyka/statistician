import json

import pytest
from conftest import load_handler

handler = load_handler("private_games")

WORDLE = "Wordle 1,959 4/6*\n\n🟩🟩⬛⬛🟩\n🟩🟩⬛⬛🟩\n🟩🟩🟩⬛🟩\n🟩🟩🟩🟩🟩"


def call(method, path, body=None, query=None):
    response = handler.lambda_handler(
        {
            "requestContext": {"http": {"method": method, "path": path}},
            "body": json.dumps(body) if body is not None else None,
            "queryStringParameters": query,
        },
        None,
    )
    return response["statusCode"], json.loads(response["body"])


def post(results):
    return call("POST", "/private/games/results/batch", {"results": results})


def test_batch_reports_each_record_by_its_index(nyt_states):
    status, body = post(
        [
            {"game": "wordle", "source": "share_text", "raw": WORDLE},
            {"game": "tetris", "source": "share_text", "raw": "x"},
            {"game": "wordle", "source": "nyt_state", "raw": nyt_states["wordle_2026_10_30"]},
            {"game": "hueman", "source": "share_text", "raw": "HUEMAN #193 🎨\nLevel 15 of 60 · 0:33 · Top 6%"},
        ]
    )
    assert status == 200
    assert (body["created"], body["upgraded"], body["unchanged"]) == (1, 1, 0)
    assert [(r["index"], r["status"]) for r in body["results"]] == [(0, "created"), (2, "upgraded")]
    assert [e["index"] for e in body["errors"]] == [1, 3]
    assert "puzzle_date" in body["errors"][1]["message"]


def test_batch_returns_parser_warnings():
    _, body = post(
        [{"game": "wordle", "source": "share_text", "raw": WORDLE, "puzzle_date": "2026-11-01"}]
    )
    assert body["results"][0]["warnings"]


@pytest.mark.parametrize("body", [None, {}, {"results": []}, {"results": "x"}, ["x"]])
def test_batch_rejects_bad_bodies(body):
    status, _ = call("POST", "/private/games/results/batch", body)
    assert status == 400


def test_batch_rejects_invalid_json():
    response = handler.lambda_handler(
        {"requestContext": {"http": {"method": "POST", "path": "/private/games/results/batch"}}, "body": "{"},
        None,
    )
    assert response["statusCode"] == 400


def test_list_filters_and_hides_raw_by_default():
    post(
        [
            {"game": "wordle", "source": "share_text", "raw": WORDLE},
            {"game": "wordle", "source": "share_text", "raw": "Wordle 1,959 3/6", "player": "sam"},
            {"game": "pour", "source": "share_text", "raw": "Pour #72 · 353/500\n⭐⭐⬛🟥🟧", "puzzle_date": "2026-12-11"},
        ]
    )

    status, body = call("GET", "/private/games/results", query={"game": "wordle"})
    assert status == 200
    assert len(body["items"]) == 2
    assert "sources" not in body["items"][0]

    _, body = call("GET", "/private/games/results", query={"player": "sam", "raw": "true"})
    assert [i["player"] for i in body["items"]] == ["sam"]
    assert "sources" in body["items"][0]

    _, body = call("GET", "/private/games/results", query={"from": "2026-12-01", "to": "2026-12-31"})
    assert [i["game"] for i in body["items"]] == ["pour"]

    _, body = call("GET", "/private/games/results")
    assert len(body["items"]) == 3


@pytest.mark.parametrize(
    "query",
    [
        {"game": "tetris"},
        {"player": "Not Slug"},
        {"from": "soon"},
        {"to": "2026-13-01"},
        {"from": "20261211"},
        {"from": "2026-12-31", "to": "2026-12-01"},
    ],
)
def test_list_rejects_bad_filters(query):
    status, _ = call("GET", "/private/games/results", query=query)
    assert status == 400


def test_other_routes_are_405():
    status, _ = call("DELETE", "/private/games/results")
    assert status == 405


def test_malformed_records_are_reported_by_index_not_crashes():
    status, body = post(
        [
            {"game": "wordle", "source": [], "raw": WORDLE},
            {"game": "wordle", "source": "nyt_state", "raw": {"game": "wordleV2", "print_date": "2026-01-01", "game_data": {"boardState": [1], "status": "WIN"}}},
            {"game": "wordle", "source": "share_text", "raw": WORDLE},
        ]
    )
    assert status == 200
    assert [e["index"] for e in body["errors"]] == [0, 1]
    assert body["created"] == 1


def test_batch_size_is_capped():
    status, _ = post([{"game": "wordle", "source": "share_text", "raw": WORDLE}] * (handler.MAX_BATCH + 1))
    assert status == 400
