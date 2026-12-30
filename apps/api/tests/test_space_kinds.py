from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.spaces import evidence, kinds
from knowledge_assistant.spaces.kinds import KindName

ROWS = [
    {"kind": "Hazard", "name": "Falls from height"},
    {"kind": "hazard", "name": "Slips and trips"},
    {"kind": "Information type", "name": "Short Term"},
    {"kind": "Risk", "name": "Fire"},
]


@pytest.fixture
def space(monkeypatch: pytest.MonkeyPatch) -> dict:
    stored: dict = {"_id": "s"}

    async def find_one(query: dict, _: dict) -> dict:
        return stored

    async def update_one(query: dict, change: dict) -> None:
        stored.update(change["$set"])

    collection = SimpleNamespace(find_one=find_one, update_one=update_one)
    monkeypatch.setattr(evidence, "spaces", collection)
    monkeypatch.setattr(evidence, "kind_joins", AsyncMock(return_value={}))
    monkeypatch.setattr(kinds, "spaces", collection)
    monkeypatch.setattr(kinds, "rows", AsyncMock(return_value=ROWS))
    monkeypatch.setattr(kinds, "published_ids", AsyncMock(return_value=["d"]))
    return stored


async def test_a_kind_spelt_two_ways_is_one_kind_with_every_thing_it_names(space: dict) -> None:
    found = await kinds.space_kinds("s")
    assert found[0] == {
        "kind": "Hazard",
        "entities": 2,
        "examples": ["Falls from height", "Slips and trips"],
    }
    assert [item["kind"] for item in found[1:]] == ["Information type", "Risk"]


async def test_renaming_a_kind_to_another_joins_them_and_earlier_renames_follow(
    space: dict,
) -> None:
    await kinds.name_kind("s", KindName(kind="Risk", name="Danger"), {})
    found = await kinds.name_kind("s", KindName(kind="Danger", name="Hazard"), {})
    assert found[0] == {
        "kind": "Hazard",
        "entities": 3,
        "examples": ["Falls from height", "Slips and trips", "Fire"],
    }
    assert evidence.shown("RISK", space["kind_names"]) == "Hazard"
    assert evidence.shown(None, space["kind_names"]) is None
