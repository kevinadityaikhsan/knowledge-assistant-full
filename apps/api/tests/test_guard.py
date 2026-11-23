from typing import Self

import pytest
from bson import ObjectId

from knowledge_assistant.chat import guard
from knowledge_assistant.chat.guard import MAX_CHARS, UNCLEAR_REPLY, format_problem


@pytest.mark.parametrize("text", ["", "   ", "???!!!", "a" * (MAX_CHARS + 1)])
def test_unclear_messages_get_the_canned_reply(text: str) -> None:
    assert format_problem(text) == UNCLEAR_REPLY


@pytest.mark.parametrize("text", ["What is the claim deadline?", "Cuti tahunan berapa hari?"])
def test_clear_questions_pass(text: str) -> None:
    assert format_problem(text) is None


class Counters:
    """Redis counters for the guard."""

    def __init__(self) -> None:
        self.values: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return str(self.values[key]) if key in self.values else None

    def pipeline(self, transaction: bool) -> "Counters":
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def incr(self, key: str) -> Self:
        self.values[key] = self.values.get(key, 0) + 1
        return self

    def expire(self, *_: object, **__: object) -> Self:
        return self

    async def execute(self) -> list:
        return []


async def test_only_answered_requests_count_towards_the_repeat_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(guard, "redis", Counters())
    room, question = ObjectId(), "What is the claim deadline?"
    normal = guard.variant(None, False, ["finance"], "")
    others = [
        guard.variant("high", False, ["finance"], ""),
        guard.variant(None, False, ["finance", "hr"], ""),
        guard.variant(None, False, ["finance"], f"{ObjectId()}/"),
    ]
    # Failed attempts are never recorded, so a retry after them is answered.
    for _ in range(3):
        assert await guard.repeat_problem(room, question, normal) is None
    for _ in range(guard.REPEAT_LIMIT):
        assert await guard.repeat_problem(room, question, normal) is None
        await guard.record_answer(room, question, normal)
    assert await guard.repeat_problem(room, "what is the  claim deadline?", normal)
    # Another effort, a changed scope or another selected view makes it a new request.
    for other in others:
        assert await guard.repeat_problem(room, question, other) is None
