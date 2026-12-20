"""Statistician MCP server for daily puzzle game results.

A remote MCP server over streamable HTTP, run statelessly: every POST is one
JSON-RPC message answered with plain JSON, so there are no sessions and no
SSE, which is what fits a Lambda behind API Gateway.

Auth is a secret path segment (``/mcp/<secret>``), read from Parameter Store.
Anything else gets a bare 404, so the endpoint doesn't confirm it exists. All
auth lives in ``authorized()``, so swapping in OAuth later touches only that
function and the Terraform. Never log the request path: it carries the
secret.

Tools call common/ directly, the same code the private HTTP API uses.
"""

import base64
import hmac
import json
import os
import time

import boto3
from common.games_parse import GAMES, SOURCES, GameParseError, detect_game, is_iso_date
from common.games_recompute import OWNER, recompute_games
from common.games_stats import compute_game_stats, compute_overall_stats, head_to_head
from common.games_table import (
    is_player_slug,
    list_players,
    list_results,
    prepare_record,
    put_player,
    put_results_batch,
    put_snapshot,
)
from common.response import json_default

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SERVER_INFO = {"name": "statistician-games", "title": "Statistician games", "version": "1.0.0"}
SECRET_TTL_S = 300  # how long a rotated secret can take to apply
MAX_LOG_BATCH = 500  # each result is its own conditional write
DEFAULT_LIMIT = 200

INSTRUCTIONS = """\
Daily puzzle game results (Wordle, Connections, Krillion, NYT crosswords and
others) for Ben and his roommates. Results are stored raw and parsed server
side: send share text exactly as shared, or NYT state / Krillion localStorage
JSON as-is.

Players are slugs; Ben is "ben" and is the default. Other players' results are
private: never repeat them anywhere public, and never suggest making a stat
public from them. Stats for other players and comparisons are computed on
read and never stored.

Re-sending a result is safe. A richer source (NYT state over share text)
upgrades it; anything else is a no-op."""

_SSM = boto3.client("ssm")
_secret_cache: dict = {"value": None, "fetched_at": 0.0}


# --- Auth -------------------------------------------------------------------


def _current_secret() -> str | None:
    now = time.monotonic()
    if _secret_cache["value"] is None or now - _secret_cache["fetched_at"] > SECRET_TTL_S:
        response = _SSM.get_parameter(Name=os.environ["MCP_SECRET_PARAMETER"], WithDecryption=True)
        _secret_cache.update(value=response["Parameter"]["Value"], fetched_at=now)
    return _secret_cache["value"]


def authorized(event: dict) -> bool:
    supplied = (event.get("pathParameters") or {}).get("secret") or ""
    secret = _current_secret()
    # Fail closed until a real secret is set (Terraform creates a placeholder).
    if not secret or secret == "PLACEHOLDER" or len(secret) < 32:
        return False
    return hmac.compare_digest(supplied.encode(), secret.encode())


# --- Tools ------------------------------------------------------------------

_PLAYER = {"type": "string", "description": 'Player slug, e.g. "ben" (the default) or a roommate.'}
_GAME = {"type": "string", "enum": list(GAMES)}
_DATE = {"type": "string", "format": "date", "description": "YYYY-MM-DD"}

TOOLS = [
    {
        "name": "log_results",
        "title": "Log game results",
        "description": (
            "Store a batch of game results. Each is stored raw and parsed. "
            "Returns created, upgraded or unchanged for each, plus per-index errors. "
            "`game` can be left out for share text and is detected. `puzzle_date` "
            "is required only for games whose puzzle number doesn't imply a date "
            "(freehand, vocalstim, HUEMAN, TempoTuner, dialed.gg): use the day it was "
            "played. TempoTuner shares only an image: log it typed up as "
            "'TempoTuner Daily #N', the song, '<yours> you · <actual> actual BPM', "
            "'🎯 <score>/100'. For a Krillion export (the krillion:stats:v1 "
            "localStorage value), send each day in its `history` as its own record: "
            "game krillion, source krillion_local, raw the day's entry."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "maxItems": MAX_LOG_BATCH,
                    "items": {
                        "type": "object",
                        "properties": {
                            "game": _GAME,
                            "source": {"type": "string", "enum": list(SOURCES), "default": "share_text"},
                            "raw": {
                                "description": "Share text as a string, or the NYT state / Krillion entry as an object.",
                                "type": ["string", "object"],
                            },
                            "player": _PLAYER,
                            "puzzle_date": _DATE,
                            "played_at": {"type": "string", "description": "ISO 8601 timestamp, if known."},
                        },
                        "required": ["raw"],
                    },
                }
            },
            "required": ["results"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "list_results",
        "title": "List game results",
        "description": "Parsed results, oldest first, filtered by game, player and puzzle date range. Returns the most recent `limit` matches.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": _GAME,
                "player": _PLAYER,
                "since": _DATE,
                "until": _DATE,
                "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": DEFAULT_LIMIT},
                "include_raw": {"type": "boolean", "default": False},
            },
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_stats",
        "title": "Get game stats",
        "description": (
            'Stats for one game (or "all" for cross-game stats), computed now from '
            "the stored results, for one player and optionally compared with others. "
            "Comparisons include head-to-head records on puzzles both played. "
            "Use since/until to restrict the period."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "enum": [*GAMES, "all"]},
                "player": _PLAYER,
                "compare_with": {"type": "array", "items": {"type": "string"}},
                "since": _DATE,
                "until": _DATE,
            },
            "required": ["game"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "recompute",
        "title": "Recompute stored stats",
        "description": (
            "Re-parse results stored by an older parser and rewrite Ben's private "
            "games.* stats in the stats table, for one game or all. Only Ben's "
            "results are ever used."
        ),
        "inputSchema": {"type": "object", "properties": {"game": _GAME}},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "list_players",
        "title": "List players",
        "description": "Registered players, plus any player slug that appears in results without being registered.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "add_player",
        "title": "Add or rename a player",
        "description": "Register a player slug with a display name, or rename one.",
        "inputSchema": {
            "type": "object",
            "properties": {"player": _PLAYER, "display_name": {"type": "string", "minLength": 1}},
            "required": ["player", "display_name"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "save_nyt_snapshot",
        "title": "Save NYT lifetime stats",
        "description": "Store NYT's lifetime stats block (the `player.stats` object from a games state response) as-is, for a date.",
        "inputSchema": {
            "type": "object",
            "properties": {"snapshot_date": _DATE, "stats": {"type": "object"}},
            "required": ["snapshot_date", "stats"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
]


class ToolError(Exception):
    """A problem with the tool call the model can fix, reported as isError."""


def _date_arg(args: dict, name: str) -> str | None:
    value = args.get(name)
    if value is not None and not is_iso_date(value):
        raise ToolError(f"{name} must be a YYYY-MM-DD date")
    return value


def _range_args(args: dict) -> tuple[str | None, str | None]:
    since, until = _date_arg(args, "since"), _date_arg(args, "until")
    if since and until and since > until:
        raise ToolError("since must not be after until")
    return since, until


def _player_arg(args: dict, name: str = "player", default: str | None = OWNER) -> str | None:
    value = args.get(name, default)
    if value is not None and not is_player_slug(value):
        raise ToolError(f"{name} must be a lowercase player slug")
    return value


def _game_arg(args: dict, allow_all: bool = False) -> str | None:
    game = args.get("game")
    if game is None or game in GAMES or (allow_all and game == "all"):
        return game
    raise ToolError(f"game must be one of {', '.join(GAMES)}")


def _summary(item: dict, include_raw: bool) -> dict:
    out = {
        key: item[key]
        for key in ("game", "puzzle", "puzzle_date", "player", "best_source", "played_at", "parsed")
        if key in item
    }
    if include_raw:
        out["sources"] = item.get("sources")
    return out


def tool_log_results(args: dict) -> dict:
    records = args.get("results")
    if not isinstance(records, list) or not records:
        raise ToolError("results must be a non-empty array")
    if len(records) > MAX_LOG_BATCH:
        raise ToolError(f"results can hold at most {MAX_LOG_BATCH} records")

    errors, valid, indexes = [], [], []
    for index, record in enumerate(records):
        if isinstance(record, dict):
            record = {"source": "share_text", **record}
            if "game" not in record and isinstance(record.get("raw"), str):
                detected = detect_game(record["raw"])
                if detected:
                    record["game"] = detected
        try:
            valid.append(prepare_record(record))
        except GameParseError as error:
            errors.append({"index": index, "message": str(error)})
            continue
        indexes.append(index)

    written = (
        put_results_batch(valid)
        if valid
        else {"created": 0, "upgraded": 0, "unchanged": 0, "results": []}
    )
    results = []
    for index, result, record in zip(indexes, written["results"], valid):
        entry = {"index": index, **result, "headline": record["parsed"]["headline"]}
        if record["parsed"]["warnings"]:
            entry["warnings"] = record["parsed"]["warnings"]
        results.append(entry)

    return {
        "created": written["created"],
        "upgraded": written["upgraded"],
        "unchanged": written["unchanged"],
        "results": results,
        "errors": errors,
    }


def tool_list_results(args: dict) -> dict:
    limit = args.get("limit", DEFAULT_LIMIT)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 2000:
        raise ToolError("limit must be an integer from 1 to 2000")

    since, until = _range_args(args)
    items = list_results(
        game=_game_arg(args),
        player=_player_arg(args, default=None),
        date_from=since,
        date_to=until,
    )
    items.sort(key=lambda item: (item["puzzle_date"], item["game"], item["player"]))
    shown = items[-limit:]
    return {
        "total_matches": len(items),
        "returned": len(shown),
        "results": [_summary(item, bool(args.get("include_raw"))) for item in shown],
    }


def tool_get_stats(args: dict) -> dict:
    game = _game_arg(args, allow_all=True)
    if game is None:
        raise ToolError('game is required (a game slug, or "all")')
    player = _player_arg(args)
    others = args.get("compare_with") or []
    if not isinstance(others, list) or not all(is_player_slug(o) for o in others):
        raise ToolError("compare_with must be a list of player slugs")
    since, until = _range_args(args)

    everyone = [player, *[o for o in others if o != player]]
    results = list_results(
        game=None if game == "all" else game, date_from=since, date_to=until
    )
    results = [r for r in results if r["player"] in everyone]

    def stats_for(who: str) -> dict:
        own = [r for r in results if r["player"] == who]
        if game == "all":
            return compute_overall_stats(own)
        return compute_game_stats(game, own)

    out = {"game": game, "since": since, "until": until, "stats": {who: stats_for(who) for who in everyone}}
    if others and game != "all":
        out["head_to_head"] = [head_to_head(player, other, results) for other in everyone[1:]]
    return out


def tool_recompute(args: dict) -> dict:
    result = recompute_games(_game_arg(args))
    return {
        "reparsed": result["reparsed"],
        "stats_written": len(result["stats"]),
        "stats_deleted": result["deleted"],
        "stats": result["stats"],
    }


def tool_list_players(args: dict) -> dict:
    registered = {p["player"]: p["display_name"] for p in list_players()}
    seen = {r["player"] for r in list_results()}
    return {
        "players": [
            {"player": slug, "display_name": registered.get(slug), "registered": slug in registered}
            for slug in sorted(registered.keys() | seen)
        ]
    }


def tool_add_player(args: dict) -> dict:
    player = _player_arg(args, default=None)
    name = args.get("display_name")
    if not player or not isinstance(name, str) or not name.strip():
        raise ToolError("player and display_name are required")
    item = put_player(player, name.strip())
    return {"player": item["player"], "display_name": item["display_name"]}


def tool_save_nyt_snapshot(args: dict) -> dict:
    snapshot_date = _date_arg(args, "snapshot_date")
    stats = args.get("stats")
    if snapshot_date is None or not isinstance(stats, dict) or not stats:
        raise ToolError("snapshot_date and a non-empty stats object are required")
    put_snapshot(snapshot_date, stats)
    return {"saved": snapshot_date, "games": sorted(stats)}


TOOL_FUNCTIONS = {
    "log_results": tool_log_results,
    "list_results": tool_list_results,
    "get_stats": tool_get_stats,
    "recompute": tool_recompute,
    "list_players": tool_list_players,
    "add_player": tool_add_player,
    "save_nyt_snapshot": tool_save_nyt_snapshot,
}


# --- JSON-RPC over streamable HTTP -------------------------------------------


def _http(status: int, body: dict | None = None, headers: dict | None = None) -> dict:
    response = {"statusCode": status, "headers": {"Content-Type": "application/json", **(headers or {})}}
    response["body"] = json.dumps(body, default=json_default, ensure_ascii=False) if body is not None else ""
    return response


def _rpc_error(request_id, code: int, message: str, status: int = 200) -> dict:
    return _http(status, {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


def _rpc_result(request_id, result: dict) -> dict:
    return _http(200, {"jsonrpc": "2.0", "id": request_id, "result": result})


def _call_tool(params: dict) -> dict:
    function = TOOL_FUNCTIONS.get(params.get("name"))
    if function is None:
        raise KeyError(params.get("name"))
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        return _tool_error("arguments must be an object")
    try:
        result = function(arguments)
    except ToolError as error:
        return _tool_error(str(error))
    # Round-trip so structuredContent is plain JSON (no Decimals).
    plain = json.loads(json.dumps(result, default=json_default))
    return {
        "content": [{"type": "text", "text": json.dumps(plain, ensure_ascii=False)}],
        "structuredContent": plain,
        "isError": False,
    }


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def handle_message(message: dict) -> dict:
    """Answer one JSON-RPC message (already authorized)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(None, -32600, "Invalid request", status=400)

    method = message.get("method")
    request_id = message.get("id")

    # Notifications and responses from the client need no answer.
    if method is None or "id" not in message:
        return _http(202)

    params = message.get("params") or {}
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        return _rpc_result(
            request_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            },
        )
    if method == "ping":
        return _rpc_result(request_id, {})
    if method == "tools/list":
        return _rpc_result(request_id, {"tools": TOOLS})
    if method == "tools/call":
        try:
            return _rpc_result(request_id, _call_tool(params))
        except KeyError:
            return _rpc_error(request_id, -32602, f"Unknown tool: {params.get('name')}")
    return _rpc_error(request_id, -32601, f"Method not found: {method}")


def lambda_handler(event, context):
    if not authorized(event):
        return {"statusCode": 404, "headers": {"Content-Type": "text/plain"}, "body": "Not Found"}

    method = event["requestContext"]["http"]["method"]
    if method != "POST":
        # No SSE stream to open (GET) and no session to end (DELETE).
        return _http(405, {"message": "Method not allowed"}, {"Allow": "POST"})

    headers = {key.lower(): value for key, value in (event.get("headers") or {}).items()}
    version = headers.get("mcp-protocol-version")
    if version and version not in SUPPORTED_VERSIONS:
        return _rpc_error(None, -32600, f"Unsupported MCP-Protocol-Version: {version}", status=400)

    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode()
    try:
        message = json.loads(body)
    except json.JSONDecodeError:
        return _rpc_error(None, -32700, "Parse error", status=400)

    return handle_message(message)
