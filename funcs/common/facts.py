import json
from functools import cache
from importlib.resources import files


@cache
def _load() -> dict:
    raw = (files("common") / "static_facts.json").read_text(encoding="utf-8")
    return json.loads(raw)


def get_static_facts() -> dict[str, str]:
    """Each static fact's text, by its id."""
    return {fact["id"]: fact["text"] for fact in _load()["facts"]}


def get_stories() -> dict[str, str]:
    """The story behind each static fact that has one, by the fact's text."""
    return {
        fact["text"]: fact["story"] for fact in _load()["facts"] if fact.get("story")
    }


def get_lies(facts: dict[str, str]) -> list[dict]:
    """Every lie, with the facts it contradicts.

    `facts` is every public fact by id, including stat keys for the ones made
    from stats, so a lie can name a stat's fact in `also`. Its `truths` start
    with the fact it's written under, and leave out any that aren't public
    right now. `about` is that fact's id, so a client can group a fact's lies.
    """
    lies = []

    for fact in _load()["facts"]:
        for lie in fact.get("lies", []):
            if isinstance(lie, str):
                lie = {"text": lie}
            ids = [fact["id"], *lie.get("also", [])]
            lies.append(
                {
                    "text": lie["text"],
                    "about": fact["id"],
                    "truths": [facts[id_] for id_ in ids if id_ in facts],
                }
            )

    for text in _load().get("lies", []):
        lies.append({"text": text, "about": None, "truths": []})

    return lies
