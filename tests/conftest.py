"""Shared test setup: a moto-mocked AWS with empty Statistician tables.

The common/ modules create their boto3 Table at import time, so the mock has
to be running, and the env vars set, before any of them is imported. That's
why this happens at module level rather than in a fixture.
"""

import importlib.util
import json
import os
import re
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

os.environ.update(
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    AWS_DEFAULT_REGION="us-east-1",
    ACTIVITY_TABLE="test-activity-records",
    STATS_TABLE="test-singleton-stats",
)

_MOCK = mock_aws()
_MOCK.start()

FIXTURES = Path(__file__).parent / "fixtures"
FUNCS = Path(__file__).parent.parent / "funcs"


def _create_tables() -> None:
    dynamodb = boto3.resource("dynamodb")
    dynamodb.create_table(
        TableName=os.environ["ACTIVITY_TABLE"],
        KeySchema=[
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    dynamodb.create_table(
        TableName=os.environ["STATS_TABLE"],
        KeySchema=[{"AttributeName": "stat_key", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "stat_key", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )


@pytest.fixture(autouse=True)
def tables():
    """Fresh, empty tables for every test."""
    _create_tables()
    yield
    client = boto3.client("dynamodb")
    for name in (os.environ["ACTIVITY_TABLE"], os.environ["STATS_TABLE"]):
        client.delete_table(TableName=name)


@pytest.fixture(scope="session")
def game_log() -> list[tuple[str, str]]:
    """(timestamp, share text) for every entry in the copied game log."""
    text = (FIXTURES / "game_log.md").read_text()
    return [
        (m[1], m[2].strip())
        for m in re.finditer(r"^## (\S+)\n```\n(.*?)\n```", text, re.M | re.S)
    ]


@pytest.fixture(scope="session")
def nyt_states() -> dict:
    return json.loads((FIXTURES / "nyt_states.json").read_text())


def load_handler(name: str):
    """Import funcs/<name>/handler.py under a unique module name."""
    spec = importlib.util.spec_from_file_location(
        f"{name}_handler", FUNCS / name / "handler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
