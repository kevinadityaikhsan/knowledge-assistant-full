"""Places in line for Jev calls, whose order the Redis script keeps by number."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from redis.exceptions import RedisError

from knowledge_assistant.clients import decision_queue


async def test_indexing_calls_stand_behind_every_chat_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        decision_queue, "redis", SimpleNamespace(incr=AsyncMock(side_effect=[1, 2]))
    )
    indexing, chat = (
        await decision_queue.join("decide_indexing"),
        await decision_queue.join("decide"),
    )
    assert chat.number < indexing.number


async def test_a_call_waits_until_the_queue_gives_it_a_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits = []
    monkeypatch.setattr(decision_queue.asyncio, "sleep", AsyncMock(side_effect=waits.append))
    redis = SimpleNamespace(eval=AsyncMock(side_effect=["0.25", "30", "0"]), zrem=AsyncMock())
    monkeypatch.setattr(decision_queue, "redis", redis)
    payload = {"model": "decide_indexing", "state": "x" * 3 * decision_queue.TOKENS_PER_SECOND}
    await decision_queue.turn(decision_queue.Place("a", 7), payload)
    assert waits == [0.25, decision_queue.ASK_SECONDS]
    # A call takes as long as its share of the tokens a second allows.
    seconds = redis.eval.await_args.args[-4]
    assert 1 <= seconds < 1.01 and not redis.zrem.called


@pytest.mark.parametrize("ending", [asyncio.CancelledError(), RedisError("down")])
async def test_a_call_that_stops_waiting_frees_its_place(
    monkeypatch: pytest.MonkeyPatch, ending: BaseException
) -> None:
    redis = SimpleNamespace(
        eval=AsyncMock(side_effect=ending), zrem=AsyncMock(side_effect=RedisError)
    )
    monkeypatch.setattr(decision_queue, "redis", redis)
    with pytest.raises(type(ending)):
        await decision_queue.turn(decision_queue.Place("a", 7), {"model": "decide"})
    redis.zrem.assert_awaited_once()
