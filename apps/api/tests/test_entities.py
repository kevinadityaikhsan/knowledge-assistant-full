import pytest

from knowledge_assistant.decisions import NoulAnswer
from knowledge_assistant.indexing import entities
from knowledge_assistant.indexing.entities import (
    _decide,
    _document_pairs,
    group,
    holds,
    link,
    mentions,
    resolve,
)
from knowledge_assistant.indexing.profile import Actor, Profile, Pronoun
from knowledge_assistant.knowledge.identity import entity_id
from knowledge_assistant.usage.tracker import UsageTracker

PROFILE = Profile(
    kind="guidance",
    pronouns=[Pronoun(pronoun="you", refers_to="employers")],
    actors=[Actor(name="Employer", type="role", names=["employers", "you"])],
    reader="Employer",
    applies_to="",
    jurisdiction="",
    edition="",
    summary="",
)


def entity(name: str, kind: str, *names: str, holds: str | None = None) -> dict:
    return {"name": name, "type": kind, "names": list(names) or [name], "holds": holds}


def test_the_profile_names_and_types_the_entities_it_lists() -> None:
    found = group(mentions(PROFILE, [entity("Employers", "organisation", "the employer")]))
    assert [(g["name"], g["type"]) for g in found] == [("Employer", "role")]
    assert "you" not in found[0]["aliases"] and "the employer" in found[0]["aliases"]


def test_one_name_typed_differently_is_one_entity_unless_one_is_a_person() -> None:
    found = group(
        [
            {**entity("First-aid training", "concept"), "seed": False},
            {**entity("First aid training", "process"), "seed": False},
            {**entity("First-aid training", "process"), "seed": False},
            {**entity("Manager", "role"), "seed": False},
            {**entity("Manager", "person"), "seed": False},
        ]
    )
    assert sorted((g["name"], g["type"]) for g in found) == [
        ("First-aid training", "process"),
        ("Manager", "person"),
        ("Manager", "role"),
    ]


def test_statement_fields_link_to_the_entities_they_name() -> None:
    groups = group(mentions(PROFILE, [entity("Accident book", "form", "accident book", "BI 510")]))
    statements = [
        {"actors": ["Employer", "Director"], "object": "BI 510", "term": None},
        {"subject": "Weather"},
    ]
    unlinked = link(statements, groups)
    assert statements[0]["links"] == [("actor", "employer"), ("object", "accident book")]
    assert statements[1]["links"] == [] and unlinked == {"unlinked_actor": 1}


def test_a_person_holds_a_role_the_document_names_and_never_joins_it() -> None:
    groups = group(
        [
            {**entity("Ann Lee", "person", holds="Office manager"), "seed": False},
            {**entity("Bo Chan", "person", holds="Chief Officer"), "seed": False},
            {**entity("Office manager", "role"), "seed": False},
        ]
    )
    found, dropped = holds(groups)
    assert found == [("ann lee", "office manager")] and dropped == {"unknown_held_role": 1}


def test_close_names_become_judged_pairs_of_any_types_but_a_person_with_a_non_person() -> None:
    groups = [
        {"key": "line manager", "type": "role", "name_embedding": [1.0, 0.0]},
        {"key": "management board", "type": "organisation", "name_embedding": [1.0, 0.0]},
        {"key": "ann lee", "type": "person", "name_embedding": [1.0, 0.0]},
        {"key": "form pc 01", "type": "form", "name_embedding": [0.0, 1.0]},
        {"key": "form pc 02", "type": "form", "name_embedding": [0.0, 1.0]},
    ]
    assert [(a["key"], b["key"]) for a, b in _document_pairs(groups)] == [
        ("line manager", "management board"),
        ("form pc 01", "form pc 02"),
    ]


def test_groups_judged_the_same_share_one_id_and_an_existing_entity_comes_first() -> None:
    groups = [{"key": k} for k in ("hse", "health and safety executive", "employer", "nurse")]
    pairs = [
        (groups[0], groups[1]),
        (groups[1], {"id": "ent_hse", "existing": True}),
        (groups[2], {"id": "ent_existing", "existing": True}),
        (groups[3], {"id": "ent_far", "existing": True}),
    ]
    assert _decide("space", groups, pairs, [True, True, True, None]) == {
        "hse": "ent_hse",
        "health and safety executive": "ent_hse",
        "employer": "ent_existing",
        "nurse": entity_id("space", "nurse"),
    }


async def test_a_shared_key_is_judged_like_a_close_name_with_each_side_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def rows(cypher: str, **params: object) -> list[dict]:
        employer = {"id": "ent_employer", "name": "Employer", "type": "organisation"}
        if cypher == entities.KNOWN:
            return [{**employer, "key": "employer", "aliases": [], "profile": None}]
        employee = {"id": "ent_x", "name": "Employee", "type": "role", "aliases": None}
        return [{**employee, "profile": "Staff employed by the company.", "score": 0.9}]

    asked = []
    chances = iter([0.1, 0.97, 0.5, 0.1])

    async def judged(requests: list, tracker: UsageTracker, task: str) -> list[list[dict]]:
        asked.extend((task, request.checks[0].entry) for request in requests)
        return [[{"same_entity": NoulAnswer(type="noul", noul=next(chances))}] for _ in requests]

    monkeypatch.setattr(entities, "rows", rows)
    monkeypatch.setattr(entities, "ask", judged)
    groups = group(mentions(PROFILE, [entity("Worker", "role", "workers")]))
    for item in groups:
        item["name_embedding"] = [1.0, 0.0]
    text = "Employers report injuries. Workers keep records."
    ids, log = await resolve("space", groups, text, UsageTracker())
    assert ids == {"employer": "ent_employer", "worker": entity_id("space", "worker")}
    assert [(entry["first"][:8], entry["second"][:8], entry["outcome"]) for entry in log] == [
        ("Employer", "Worker (", "distinct"),
        ("Employer", "Employer", "merged"),
        ("Employer", "Employee", "uncertain"),
        ("Worker (", "Employee", "distinct"),
    ]
    assert {task for task, _ in asked} == {"merge"}
    assert asked[1][1]["first"]["evidence"] == "Employers report injuries. Workers keep records."
    assert asked[2][1]["second"]["evidence"] == "Staff employed by the company."
