"""A space's kinds joined where the judge holds two labels to name one sort of thing."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.indexing import kinds
from knowledge_assistant.spaces import evidence
from knowledge_assistant.usage.tracker import UsageTracker

VECTORS = {
    "hazard": [1.0, 0.0],
    "hazards": [0.99, 0.1],
    "degree of hazard": [0.9, 0.43],
    "training": [0.0, 1.0],
}


def _space(monkeypatch: pytest.MonkeyPatch, held: list[str], joins: dict, same: set) -> dict:
    """A space holding these kinds and joins, and a judge holding these pairs the same."""
    written: dict = {}

    async def judge(pairs: list, _: UsageTracker, of: str) -> list[bool]:
        assert of == "kind"
        written["asked"] = [(a["name"], b["name"]) for a, b in pairs]
        return [(a["name"], b["name"]) in same for a, b in pairs]

    async def embed(labels: list[str]) -> list[list[float]]:
        return [VECTORS[label] for label in labels]

    monkeypatch.setattr(kinds, "kind_joins", AsyncMock(return_value=joins))
    monkeypatch.setattr(kinds, "rows", AsyncMock(return_value=[{"kind": k} for k in held]))
    monkeypatch.setattr(kinds, "embedded", embed)
    monkeypatch.setattr(kinds, "judge_merges", judge)
    return written


async def test_a_new_kind_joins_the_kind_the_judge_holds_it_names_and_stays_apart_from_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written = _space(monkeypatch, ["hazard"], {"hazard": "hazard"}, {("hazards", "hazard")})
    found = await kinds.join_kinds("s", ["hazards", "degree of hazard", "training"], UsageTracker())
    # Only labels alike enough are put to the judge, and a kind the space holds names the group.
    assert ("training", "hazard") not in written["asked"]
    # The document's joins are its own output, which publication makes the space's.
    assert found == [
        {"key": "hazards", "label": "hazard"},
        {"key": "degree of hazard", "label": "degree of hazard"},
        {"key": "training", "label": "training"},
    ]


async def test_a_kind_the_space_already_holds_asks_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    written = _space(monkeypatch, ["hazard"], {"hazard": "hazard"}, set())
    assert await kinds.join_kinds("s", ["Hazard"], UsageTracker()) == [] and written == {}


async def test_a_joined_kind_is_shown_by_its_group_as_the_owner_names_that_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    space = {"kind_names": {"hazard": "Risk"}}
    monkeypatch.setattr(evidence, "spaces", SimpleNamespace(find_one=AsyncMock(return_value=space)))
    joined = {"hazards": "hazard", "hazard": "hazard"}
    monkeypatch.setattr(evidence, "kind_joins", AsyncMock(return_value=joined))
    names = await evidence.kind_names("s")
    assert evidence.shown("hazards", names) == evidence.shown("Hazard", names) == "Risk"
    assert evidence.shown("training", names) == "training"


def test_resolution_and_kind_joining_read_entities_by_the_one_published_rule() -> None:
    from knowledge_assistant.indexing import resolve
    from knowledge_assistant.knowledge.graph_store import PUBLISHED

    # What counts as an existing entity has one definition, which checks/document_state.py runs.
    assert all(PUBLISHED in query for query in (resolve.KNOWN, resolve.NEAREST, kinds.KINDS))


async def test_the_joins_in_effect_are_those_of_published_documents_the_first_standing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from conftest import Records

    from knowledge_assistant.knowledge import kinds as space_kinds

    held = Records()
    held.rows = {
        "late": {"space_id": "s", "status": "indexed", "processing": {"finished_at": "2"}}
        | {"kind_joins": [{"key": "hazards", "label": "danger"}]},
        "early": {"space_id": "s", "status": "indexed", "processing": {"finished_at": "1"}}
        | {"kind_joins": [{"key": "hazards", "label": "hazard"}]},
        "failed": {"space_id": "s", "status": "failed", "processing": {"finished_at": "0"}}
        | {"kind_joins": [{"key": "training", "label": "course"}]},
    }
    monkeypatch.setattr(space_kinds, "documents", held)
    # A failed or unpublished document's joins shape no other document's kinds.
    assert await space_kinds.kind_joins("s") == {"hazards": "hazard"}
