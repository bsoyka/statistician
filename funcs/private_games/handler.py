import json
from datetime import date

from common.games_parse import GAMES, GameParseError
from common.games_table import (
    is_player_slug,
    list_results,
    prepare_record,
    put_results_batch,
)
from common.response import json_response

# Keeps one request comfortably inside the 30s API Gateway limit.
MAX_BATCH = 1000


def validate_date(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def summarize(item: dict) -> dict:
    """A result without its raw sources, which are large and rarely needed."""
    return {key: value for key, value in item.items() if key not in ("pk", "sk", "sources")}


def lambda_handler(event, context):
    method = event["requestContext"]["http"]["method"]
    path = event["requestContext"]["http"]["path"]
    query = event.get("queryStringParameters") or {}

    if method == "POST" and path == "/private/games/results/batch":
        try:
            payload = json.loads(event.get("body") or "{}")
        except json.JSONDecodeError:
            return json_response(400, {"message": "Invalid JSON body"})

        records = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(records, list) or not records:
            return json_response(400, {"message": "results must be a non-empty array"})
        if len(records) > MAX_BATCH:
            return json_response(
                400, {"message": f"results can hold at most {MAX_BATCH} records"}
            )

        # Validate and parse up front, in the caller's order, so every error and
        # result carries the caller's own index.
        errors = []
        valid = []
        indexes = []
        for index, record in enumerate(records):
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
        results = [
            {"index": index, **result, "warnings": record["parsed"]["warnings"]}
            for index, result, record in zip(indexes, written["results"], valid)
        ]

        return json_response(
            200,
            {
                "created": written["created"],
                "upgraded": written["upgraded"],
                "unchanged": written["unchanged"],
                "results": results,
                "errors": errors,
            },
        )

    if method == "GET" and path == "/private/games/results":
        game = query.get("game")
        if game is not None and game not in GAMES:
            return json_response(400, {"message": f"game must be one of {GAMES}"})

        player = query.get("player")
        if player is not None and not is_player_slug(player):
            return json_response(400, {"message": "player must be a lowercase slug"})

        date_from = query.get("from")
        date_to = query.get("to")
        for name, value in (("from", date_from), ("to", date_to)):
            if value is not None and not validate_date(value):
                return json_response(
                    400, {"message": f"{name} must be an ISO date (YYYY-MM-DD)"}
                )

        items = list_results(
            game=game, player=player, date_from=date_from, date_to=date_to
        )
        if query.get("raw") != "true":
            items = [summarize(item) for item in items]

        return json_response(200, {"items": items})

    return json_response(405, {"message": "Method not allowed"})
