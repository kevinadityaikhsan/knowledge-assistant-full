import asyncio

import pytest
from bson import ObjectId

from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.indexing import pipeline
from knowledge_assistant.usage.tracker import UsageTracker


async def test_a_failed_call_stops_the_others_and_is_raised_as_it_was() -> None:
    finished: list[str] = []

    async def fails() -> None:
        raise ValueError("page 10 failed")

    async def slow() -> None:
        await asyncio.sleep(0.2)
        finished.append("slow")

    with pytest.raises(ValueError, match="page 10 failed"):
        await gather_calls([slow(), fails()])
    await asyncio.sleep(0.3)
    assert finished == []


async def test_a_failed_stage_records_what_its_finished_calls_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updates: list[dict] = []

    class Documents:
        async def update_one(self, _: dict, update: dict) -> None:
            updates.append(update)

    monkeypatch.setattr(pipeline, "documents", Documents())

    async def work(tracker: UsageTracker, _: object) -> None:
        tracker.cost += 0.1
        raise RuntimeError("page 10 failed")

    document = {"_id": ObjectId(), "processing": {"attempts": 2}}
    with pytest.raises(RuntimeError):
        await pipeline.run_stage(document, "ocr", 10, work)
    stage = updates[-1]["$push"]["processing.stages"]
    assert stage["error"] == "RuntimeError: page 10 failed"
    assert (stage["attempt"], stage["cost_usd"]) == (2, 0.1)
    assert updates[-1]["$inc"]["usage.cost_usd"] == 0.1
