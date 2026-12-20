import base64
import json
import os

import boto3
import pytest
from common.stats_table import get_all_stats
from conftest import load_handler

os.environ["MCP_SECRET_PARAMETER"] = "/statistician/test/mcp/path-secret"
handler = load_handler("mcp_games")

SECRET = "s3cr3t-" + "x" * 40
WORDLE = "Wordle 1,959 4/6*\n\n🟩🟩⬛⬛🟩\n🟩🟩⬛⬛🟩\n🟩🟩🟩⬛🟩\n🟩🟩🟩🟩🟩"


def set_secret(value):
    boto3.client("ssm").put_parameter(
        Name=os.environ["MCP_SECRET_PARAMETER"], Value=value, Type="SecureString", Overwrite=True
    )
    handler._secret_cache.update(value=None, fetched_at=0.0)


@pytest.fixture(autouse=True)
def secret():
    set_secret(SECRET)


def request(body, secret=SECRET, method="POST", headers=None, raw_body=None, b64=False):
    payload = raw_body if raw_body is not None else json.dumps(body)
    if b64:
        payload = base64.b64encode(payload.encode()).decode()
    return handler.lambda_handler(
        {
            "requestContext": {"http": {"method": method, "path": f"/mcp/{secret}"}},
            "pathParameters": {"secret": secret},
            "headers": headers or {},
            "body": payload,
            "isBase64Encoded": b64,
        },
        None,
    )


def rpc(method, params=None, request_id=1):
    response = request({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
    assert response["statusCode"] == 200, response
    body = json.loads(response["body"])
    assert body["id"] == request_id
    return body


def call(name, arguments=None):
    result = rpc("tools/call", {"name": name, "arguments": arguments or {}})["result"]
    return result


def ok(name, arguments=None):
    result = call(name, arguments)
    assert result["isError"] is False, result
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


# --- Auth -------------------------------------------------------------------


@pytest.mark.parametrize("supplied", ["wrong", "", SECRET + "x", SECRET[:-1]])
def test_wrong_secret_is_a_bare_404(supplied):
    response = request({"jsonrpc": "2.0", "id": 1, "method": "ping"}, secret=supplied)
    assert response["statusCode"] == 404
    assert "secret" not in response["body"].lower()


@pytest.mark.parametrize("stored", ["PLACEHOLDER", "short"])
def test_fails_closed_without_a_real_secret(stored):
    set_secret(stored)
    response = request({"jsonrpc": "2.0", "id": 1, "method": "ping"}, secret=stored)
    assert response["statusCode"] == 404


def test_rotated_secret_applies_after_the_cache_expires():
    assert request({"jsonrpc": "2.0", "id": 1, "method": "ping"})["statusCode"] == 200
    new = "rotated-" + "y" * 40
    boto3.client("ssm").put_parameter(
        Name=os.environ["MCP_SECRET_PARAMETER"], Value=new, Type="SecureString", Overwrite=True
    )
    # Still cached...
    assert request({"jsonrpc": "2.0", "id": 1, "method": "ping"})["statusCode"] == 200
    # ...until the TTL runs out.
    handler._secret_cache["fetched_at"] -= handler.SECRET_TTL_S + 1
    assert request({"jsonrpc": "2.0", "id": 1, "method": "ping"})["statusCode"] == 404
    assert request({"jsonrpc": "2.0", "id": 1, "method": "ping"}, secret=new)["statusCode"] == 200


# --- Protocol ---------------------------------------------------------------


def test_initialize_negotiates_the_version():
    result = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert "roommates" in result["instructions"]

    result = rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]
    assert result["protocolVersion"] == handler.SUPPORTED_VERSIONS[0]


def test_notifications_get_202():
    response = request({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert response["statusCode"] == 202
    assert response["body"] == ""


def test_tools_list():
    tools = rpc("tools/list")["result"]["tools"]
    assert {t["name"] for t in tools} == set(handler.TOOL_FUNCTIONS)
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"


def test_protocol_errors():
    assert rpc("nope")["error"]["code"] == -32601
    assert rpc("tools/call", {"name": "nope"})["error"]["code"] == -32602
    assert request(None, raw_body="{")["statusCode"] == 400
    assert request([{"jsonrpc": "2.0", "id": 1, "method": "ping"}])["statusCode"] == 400
    assert request({"jsonrpc": "2.0", "id": 1, "method": "ping"}, method="GET")["statusCode"] == 405
    response = request({"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"MCP-Protocol-Version": "1999-01-01"})
    assert response["statusCode"] == 400


def test_base64_bodies():
    response = request({"jsonrpc": "2.0", "id": 7, "method": "ping"}, b64=True)
    assert json.loads(response["body"]) == {"jsonrpc": "2.0", "id": 7, "result": {}}


# --- Tools ------------------------------------------------------------------


def test_log_results_detects_games_and_reports_by_index(nyt_states):
    out = ok(
        "log_results",
        {
            "results": [
                {"raw": WORDLE},
                {"raw": "not a game"},
                {"source": "nyt_state", "game": "wordle", "raw": nyt_states["wordle_2026_10_30"]},
                {"raw": "HUEMAN #193 🎨\nLevel 15 of 60 · 0:33 · Top 6%", "puzzle_date": "2026-12-19"},
            ]
        },
    )
    assert (out["created"], out["upgraded"], out["unchanged"]) == (2, 1, 0)
    assert [(r["index"], r["status"], r["game"]) for r in out["results"]] == [
        (0, "created", "wordle"),
        (2, "upgraded", "wordle"),
        (3, "created", "hueman"),
    ]
    assert out["results"][0]["headline"] == 4
    assert [e["index"] for e in out["errors"]] == [1]


def test_bad_arguments_are_tool_errors_not_crashes():
    assert call("log_results", {"results": []})["isError"] is True
    assert call("get_stats", {})["isError"] is True
    assert call("get_stats", {"game": "tetris"})["isError"] is True
    assert call("list_results", {"since": "soon"})["isError"] is True
    assert call("list_results", {"limit": 0})["isError"] is True
    assert call("get_stats", {"game": "wordle", "compare_with": ["Not Slug"]})["isError"] is True
    assert call("list_results", {"since": "20261211"})["isError"] is True
    assert call("get_stats", {"game": "wordle", "since": "2026-12-31", "until": "2026-12-01"})["isError"] is True


def test_list_results_limit_and_raw():
    ok(
        "log_results",
        {
            "results": [
                {"raw": f"HUEMAN #{n}\nLevel {n - 60} of 60 · 0:30", "puzzle_date": f"2026-12-{n - 60:02}"}
                for n in range(70, 75)
            ]
        },
    )
    out = ok("list_results", {"game": "hueman", "limit": 2})
    assert out["total_matches"] == 5
    assert [r["puzzle"] for r in out["results"]] == ["73", "74"]
    assert "sources" not in out["results"][0]
    assert "sources" in ok("list_results", {"limit": 1, "include_raw": True})["results"][0]
    assert ok("list_results", {"since": "2026-12-13"})["total_matches"] == 2


def test_get_stats_compares_players_on_read_without_storing_anything():
    ok(
        "log_results",
        {
            "results": [
                {"raw": WORDLE},
                {"raw": "Wordle 1,959 2/6", "player": "sam"},
                {"raw": "Wordle 1,960 5/6"},
                {"raw": "Wordle 1,960 5/6", "player": "sam"},
                {"raw": "Wordle 1,961 3/6", "player": "sam"},
            ]
        },
    )
    out = ok("get_stats", {"game": "wordle", "compare_with": ["sam"]})
    assert out["stats"]["ben"]["played_total"] == 2
    assert out["stats"]["sam"]["played_total"] == 3
    [h2h] = out["head_to_head"]
    assert (h2h["shared_puzzles"], h2h["wins"], h2h["losses"], h2h["ties"]) == (2, 0, 1, 1)
    assert h2h["puzzles"][0] == {"puzzle_date": "2026-10-30", "puzzle": "1959", "ben": 4, "sam": 2, "result": "loss"}

    overall = ok("get_stats", {"game": "all", "player": "sam"})
    assert overall["stats"]["sam"]["results_total"] == 3

    assert get_all_stats() == []


def test_recompute_writes_only_bens_stats():
    ok("log_results", {"results": [{"raw": WORDLE}, {"raw": "Wordle 1,959 1/6", "player": "sam"}]})
    out = ok("recompute", {"game": "wordle"})
    assert out["stats"]["games.wordle.avg_guesses"] == 4
    assert {item["stat_key"] for item in get_all_stats()} == set(out["stats"])


def test_players():
    ok("log_results", {"results": [{"raw": WORDLE, "player": "sam"}]})
    ok("add_player", {"player": "ben", "display_name": "Ben"})
    assert ok("list_players")["players"] == [
        {"player": "ben", "display_name": "Ben", "registered": True},
        {"player": "sam", "display_name": None, "registered": False},
    ]
    assert call("add_player", {"player": "ben"})["isError"] is True


def test_save_nyt_snapshot():
    out = ok("save_nyt_snapshot", {"snapshot_date": "2026-12-19", "stats": {"wordle": {"gamesPlayed": 10}}})
    assert out == {"saved": "2026-12-19", "games": ["wordle"]}
    assert call("save_nyt_snapshot", {"snapshot_date": "2026-12-19", "stats": {}})["isError"] is True
