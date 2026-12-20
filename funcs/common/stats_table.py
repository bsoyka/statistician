import os
from datetime import datetime, timezone
from decimal import Decimal
from html import escape

import boto3

from common.dynamo import scan_all

_TABLE_NAME = os.environ["STATS_TABLE"]
_TABLE = boto3.resource("dynamodb").Table(_TABLE_NAME)


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_all_stats() -> list[dict]:
    return scan_all(_TABLE)


def get_public_stats() -> list[dict]:
    return scan_all(
        _TABLE,
        FilterExpression="#public = :true",
        ExpressionAttributeNames={"#public": "public"},
        ExpressionAttributeValues={":true": True},
    )


def get_stat(stat_key: str) -> dict | None:
    resp = _TABLE.get_item(Key={"stat_key": stat_key})
    return resp.get("Item")


def delete_stat(stat_key: str) -> None:
    _TABLE.delete_item(Key={"stat_key": stat_key})


def put_stat(
    stat_key: str,
    value: int | Decimal | str,
    label: str | None = None,
    public: bool | None = None,
    fun_fact_template: str | None = None,
    source: str = "manual",
) -> dict:
    existing = get_stat(stat_key) or {}

    item = {
        "stat_key": stat_key,
        "value": value,
        "label": label if label is not None else existing.get("label", stat_key),
        "public": public if public is not None else existing.get("public", False),
        "source": source,
        "updated_at": iso_now(),
    }

    if fun_fact_template is not None:
        item["fun_fact_template"] = fun_fact_template
    elif "fun_fact_template" in existing:
        item["fun_fact_template"] = existing["fun_fact_template"]

    _TABLE.put_item(Item=item)
    return item


def public_stats_as_nested_object(items: list[dict]) -> dict:
    output: dict = {}

    for item in items:
        stat_key = item["stat_key"]
        value = item["value"]

        current = output
        *parents, leaf = stat_key.split(".")

        for part in parents:
            current = current.setdefault(part, {})

        current[leaf] = value

    return output


def render_fun_fact(item: dict) -> str | None:
    """Fill in a stat's fun fact template, or return None if it can't be.

    Text values only support a plain ``{value}``, so a numeric template left on
    a stat that now holds text is skipped. They're also escaped, since facts
    can contain HTML and the website renders them that way.
    """
    template = item.get("fun_fact_template")
    if not template:
        return None

    value = item.get("value")
    if isinstance(value, str):
        value = escape(value, quote=False)

    try:
        return template.format_map(_ExpressionMap(value))
    except (
        AttributeError,
        IndexError,
        KeyError,
        SyntaxError,
        TypeError,
        ValueError,
        ZeroDivisionError,
    ):
        return None


class _ExpressionMap:
    """Mapping that evaluates simple arithmetic expressions against `value`.

    Allows format strings like ``{value:,}`` or ``{value/365:,.0f}``.
    The key is evaluated as a Python expression with ``value`` in scope,
    so any valid numeric expression referencing ``value`` will work.
    When ``value`` is text, only ``value`` itself is allowed.
    """

    def __init__(self, value: object) -> None:
        self._value = value

    def __getitem__(self, key: str) -> object:
        if isinstance(self._value, str) and key != "value":
            raise ValueError("Text values don't support expressions")

        return eval(key, {"__builtins__": {}}, {"value": self._value})  # noqa: S307

    def __contains__(self, key: object) -> bool:
        try:
            self[key]  # type: ignore[arg-type]
            return True
        except Exception:
            return False


def get_public_fun_facts() -> dict[str, str]:
    """Each public stat's fun fact, by its stat key."""
    facts: dict[str, str] = {}

    for item in get_public_stats():
        rendered = render_fun_fact(item)
        if rendered:
            facts[item["stat_key"]] = rendered

    return facts
