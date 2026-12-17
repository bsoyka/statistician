import json

from common.response import json_response
from common.stats_table import get_all_stats, get_stat, put_stat

MAX_TEXT_LENGTH = 200


def parse_value(value: object) -> int | str:
    """Validate a stat value from a request, trimming it if it's text.

    Raises ValueError with a message for the client if it isn't acceptable.
    """
    # bool is a subclass of int, so it has to be ruled out first.
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("value must be an integer or text")

    if isinstance(value, int):
        return value

    text = value.strip()
    if not text:
        raise ValueError("text value must not be empty")
    if len(text) > MAX_TEXT_LENGTH:
        raise ValueError(f"text value must be at most {MAX_TEXT_LENGTH} characters")

    return text


def lambda_handler(event, context):
    method = event["requestContext"]["http"]["method"]
    path_params = event.get("pathParameters") or {}

    if method == "GET":
        stat_key = path_params.get("key")
        if stat_key:
            item = get_stat(stat_key)
            if not item:
                return json_response(404, {"message": "Stat not found"})
            return json_response(200, item)

        return json_response(200, {"items": get_all_stats()})

    if method == "PUT":
        stat_key = path_params.get("key")
        if not stat_key:
            return json_response(400, {"message": "Missing stat key"})

        try:
            payload = json.loads(event.get("body") or "{}")
        except json.JSONDecodeError:
            return json_response(400, {"message": "Invalid JSON body"})

        label = payload.get("label")
        public = payload.get("public")
        fun_fact_template = payload.get("fun_fact_template")

        try:
            value = parse_value(payload.get("value"))
        except ValueError as error:
            return json_response(400, {"message": str(error)})

        item = put_stat(
            stat_key=stat_key,
            value=value,
            label=label,
            public=public,
            fun_fact_template=fun_fact_template,
        )
        return json_response(200, item)

    return json_response(405, {"message": "Method not allowed"})
