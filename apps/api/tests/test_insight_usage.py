"""The admins' usage numbers, knowledge gaps and what they tick off."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId

from knowledge_assistant.insights import router, usage
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import iso, now


def answer(question: str, missing: str, user: ObjectId, at: datetime) -> dict:
    return {
        "_id": ObjectId(),
        "user_id": user,
        "question": question,
        "created_at": at,
        "space_ids": ["hr"],
        "coverage": {"level": "none", "missing": missing, "documents_lack_it": True},
    }


def found(monkeypatch: pytest.MonkeyPatch, messages: list[dict]) -> MagicMock:
    cursor = MagicMock(to_list=AsyncMock(return_value=messages))
    cursor.sort.return_value = cursor.limit.return_value = cursor
    find = MagicMock(return_value=cursor)
    monkeypatch.setattr(router, "messages", SimpleNamespace(find=find))
    return find


async def test_gaps_join_the_questions_that_ask_for_the_same_missing_information(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    at, (one, two) = now(), (ObjectId(), ObjectId())
    rate = [
        answer("What was the rate in 2022?", "Rate in 2022", one, at),
        answer("2022 rate?", "Rate in 2022", two, at - timedelta(hours=1)),
        answer("What was the rate in 2022?", "Rate in 2022", one, at - timedelta(hours=2)),
    ]
    find = found(monkeypatch, [answer("Any fines?", "Fines", one, at), *rate])
    gaps = await router.knowledge_gaps({}, None, 30, False)
    assert [(gap["missing"], gap["count"], gap["people"]) for gap in gaps] == [
        ("Rate in 2022", 3, 2),
        ("Fines", 1, 1),
    ]
    assert gaps[0]["questions"] == ["What was the rate in 2022?", "2022 rate?"]
    assert gaps[0]["last_at"] == iso(at)
    assert gaps[0]["message_ids"] == [str(message["_id"]) for message in rate]
    assert "user_id" not in gaps[0]
    query = find.call_args.args[0]
    assert query["coverage.documents_lack_it"] is True
    assert query["reviewed"] == {"$ne": True}


async def test_the_gaps_ticked_off_are_listed_on_their_own(monkeypatch: pytest.MonkeyPatch) -> None:
    find = found(monkeypatch, [])
    assert await router.knowledge_gaps({}, None, 30, True) == []
    assert find.call_args.args[0]["reviewed"] is True


@pytest.mark.parametrize("done", [True, False])
async def test_ticking_off_changes_only_answers(
    monkeypatch: pytest.MonkeyPatch, done: bool
) -> None:
    update = AsyncMock(return_value=SimpleNamespace(matched_count=1))
    monkeypatch.setattr(usage, "messages", SimpleNamespace(update_many=update))
    ids = [ObjectId()]
    await router.review_answers(router.Review(message_ids=[str(ids[0])], done=done), {})
    query, change = update.await_args.args
    assert query == {"_id": {"$in": ids}, "role": "assistant"}
    assert change == ({"$set": {"reviewed": True}} if done else {"$unset": {"reviewed": ""}})
    update.return_value.matched_count = 0
    with pytest.raises(ApiError):
        await router.review_answers(router.Review(message_ids=[str(ids[0])], done=done), {})


async def test_usage_fills_days_without_questions_and_separates_unused_documents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    today = datetime.now(usage.JAKARTA).date()
    used, unused = ObjectId(), ObjectId()
    counts = {"questions": 4, "full": 2, "partial": 1, "none": 1}

    class Rows:
        def __init__(self, rows: list[dict]) -> None:
            self.rows = rows

        async def to_list(self) -> list[dict]:
            return self.rows

        async def __aiter__(self):
            for row in self.rows:
                yield row

    async def aggregate(pipeline: list[dict]) -> Rows:
        assert pipeline[0]["$match"]["status"] == "completed"
        group = pipeline[-1]["$group"]
        if "answers" in group:
            return Rows([{"_id": str(used), "answers": 3}, {"_id": str(ObjectId()), "answers": 9}])
        if "people" in group:
            people = {"people": [ObjectId(), ObjectId()], "helpful": 1, "unhelpful": 0}
            return Rows([{"_id": None, **counts, **people}])
        return Rows([{"_id": str(today), **counts}])

    active = MagicMock()
    active.sort.return_value.to_list = AsyncMock(
        return_value=[{"_id": used, "filename": "A.pdf"}, {"_id": unused, "filename": "B.pdf"}]
    )
    monkeypatch.setattr(usage, "messages", SimpleNamespace(aggregate=aggregate))
    monkeypatch.setattr(usage, "documents", SimpleNamespace(find=lambda *_: active))
    result = await usage.usage(7, None)
    assert (result["questions"], result["people"], result["previous"]["people"]) == (4, 2, 2)
    assert [day["questions"] for day in result["daily"]] == [0, 0, 0, 0, 0, 0, 4]
    assert result["daily"][0]["date"] == str(today - timedelta(days=6))
    assert result["documents"] == [{"id": str(used), "filename": "A.pdf", "answers": 3}]
    assert [doc["filename"] for doc in result["unused_documents"]] == ["B.pdf"]
