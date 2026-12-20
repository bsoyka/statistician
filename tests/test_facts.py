import json
import re

from common.facts import _load
from common.stats_table import put_stat
from conftest import load_handler

handler = load_handler("public_facts")

DATA = _load()
IDS = [fact["id"] for fact in DATA["facts"]]


def get():
    response = handler.lambda_handler(
        {"requestContext": {"http": {"method": "GET", "path": "/public/facts"}}},
        None,
    )
    return response["statusCode"], json.loads(response["body"])


def every_lie():
    for fact in DATA["facts"]:
        for lie in fact.get("lies", []):
            yield lie if isinstance(lie, dict) else {"text": lie}
    for text in DATA.get("lies", []):
        yield {"text": text}


# The static facts file is written by hand, so these catch typos before a
# deploy does


def test_fact_ids_are_unique_slugs():
    assert len(IDS) == len(set(IDS))
    for id_ in IDS:
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", id_), id_


def test_every_fact_and_lie_has_text():
    for fact in DATA["facts"]:
        assert fact["text"].strip(), fact["id"]
    for lie in every_lie():
        assert lie["text"].strip()


def test_no_lie_repeats_or_matches_a_fact():
    lies = [lie["text"] for lie in every_lie()]
    assert len(lies) == len(set(lies))
    facts = {fact["text"] for fact in DATA["facts"]}
    assert not facts & set(lies)


def test_also_names_a_fact_or_a_stat():
    # Stat keys have dots, and fact ids don't, so anything without one has to
    # be a fact here. Stats can only be checked against the live table.
    for lie in every_lie():
        for id_ in lie.get("also", []):
            assert id_ in IDS or "." in id_, f"{lie['text']}: {id_}"


# The API


def test_facts_stay_a_list_of_text():
    status, body = get()
    assert status == 200
    assert sorted(body["facts"]) == sorted(fact["text"] for fact in DATA["facts"])


def test_a_lie_lists_its_fact_first():
    _, body = get()
    trombone = next(f["text"] for f in DATA["facts"] if f["id"] == "trombone")
    cello = next(lie for lie in body["lies"] if "cello" in lie["text"])
    assert cello == {
        "text": "I played the cello for about six years.",
        "about": "trombone",
        "truths": [trombone],
    }


def test_a_lie_can_contradict_a_stat_fact():
    put_stat(
        "life.schools_attended_unique",
        8,
        public=True,
        fun_fact_template="I've attended {value} different schools.",
    )
    _, body = get()
    assert "I've attended 8 different schools." in body["facts"]
    house = next(lie for lie in body["lies"] if "same house" in lie["text"])
    assert house["truths"][1] == "I've attended 8 different schools."


def test_a_private_stat_is_left_out_of_truths():
    _, body = get()
    house = next(lie for lie in body["lies"] if "same house" in lie["text"])
    assert house["truths"] == ["I've moved over a dozen times."]


def test_lies_without_a_fact_have_no_truths(monkeypatch):
    import common.facts

    data = {"facts": [], "lies": ["I've been to the moon."]}
    monkeypatch.setattr(common.facts, "_load", lambda: data)
    assert common.facts.get_lies({}) == [
        {"text": "I've been to the moon.", "about": None, "truths": []}
    ]


def test_stories_are_keyed_by_fact_text(monkeypatch):
    import common.facts

    data = {
        "facts": [
            {"id": "trombone", "text": "I played the trombone.", "story": "In band."},
            {"id": "mustard", "text": "I don't like mustard."},
        ]
    }
    monkeypatch.setattr(common.facts, "_load", lambda: data)
    assert common.facts.get_stories() == {"I played the trombone.": "In band."}


def test_every_story_has_text():
    for fact in DATA["facts"]:
        if "story" in fact:
            assert fact["story"].strip(), fact["id"]
