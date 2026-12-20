#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.14"
# dependencies = ["boto3>=1.43.51"]
# ///
"""One-time removal of fun fact templates from public stats in DynamoDB.

Only the fun_fact_template attribute is removed. Values, labels, and visibility
stay as they are, so the stats remain available from GET /public/stats.

Nothing is changed unless --apply is given. Each template is printed in full,
so keep the output if you might want to restore one.

Usage:
    uv run scripts/clear_fun_fact_templates.py [--apply] [--table TABLE] [--region REGION]

The table name defaults to "statistician-singleton-stats" and the region to "us-east-1".
"""

import argparse

KEEP = {"life.schools_attended_unique"}


def scan_all(table) -> list[dict]:
    items: list[dict] = []
    kwargs: dict = {}

    while True:
        response = table.scan(ConsistentRead=True, **kwargs)
        items.extend(response["Items"])

        if not (last_key := response.get("LastEvaluatedKey")):
            return items
        kwargs = {"ExclusiveStartKey": last_key}


def clear_templates(table, apply: bool) -> None:
    items = [
        item
        for item in scan_all(table)
        if item.get("public") and item.get("fun_fact_template")
    ]
    items.sort(key=lambda item: item["stat_key"])

    cleared = 0
    for item in items:
        stat_key = item["stat_key"]
        keep = stat_key in KEEP
        print(f"{'KEEP ' if keep else 'CLEAR'} {stat_key}: {item['fun_fact_template']}")

        if keep:
            continue
        if apply:
            table.update_item(
                Key={"stat_key": stat_key},
                UpdateExpression="REMOVE fun_fact_template",
                ConditionExpression="attribute_exists(stat_key)",
            )
        cleared += 1

    if apply:
        print(f"\nCleared {cleared} templates.")
    else:
        print(f"\nDry run: {cleared} templates would be cleared. Use --apply to do it.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="Remove the templates")
    parser.add_argument("--table", default="statistician-singleton-stats")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()

    import boto3

    table = boto3.resource("dynamodb", region_name=args.region).Table(args.table)
    clear_templates(table, apply=args.apply)


if __name__ == "__main__":
    main()
