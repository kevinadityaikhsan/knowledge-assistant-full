"""Places in line for model calls, whose order the Redis script keeps by number."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from redis.exceptions import RedisError

from knowledge_assistant.clients import model_queue


def _call(background: bool = False, tokens: float = 0) -> model_queue.Call:
    return model_queue.Call("m", tokens, 80, 100_000, background=background)


def test_background_calls_stand_behind_every_call_someone_waits_on() -> None:
    later = _call().rules("a", 2)
    background = _call(background=True).rules("b", 1)
    assert later[1] < background[1]
    # A call someone waits on may put a second's work ahead of now, a background one none.
    assert (later[3], background[3]) == (model_queue.HEADROOM, 0)


async def test_a_call_waits_until_the_queue_gives_it_a_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits = []
    monkeypatch.setattr(model_queue.asyncio, "sleep", AsyncMock(side_effect=waits.append))
    redis = SimpleNamespace(
        incr=AsyncMock(return_value=7),
        eval=AsyncMock(side_effect=["0.25", "30", "0"]),
        zrem=AsyncMock(),
    )
    monkeypatch.setattr(model_queue, "redis", redis)
    await model_queue.wait(_call(tokens=100_000))
    assert waits == [0.25, model_queue.ASK_SECONDS]
    keys, rules = redis.eval.await_args.args[2:5], redis.eval.await_args.args[5:]
    # Each model keeps its own line, and a call takes as long as its share of the tokens a second.
    assert keys == ("model-queue:m:waiting", "model-queue:m:seen", "model-queue:m:free")
    assert rules[2] == 1 and not redis.zrem.called


def test_a_call_on_a_thread_waits_for_its_turn_in_the_same_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits = []
    monkeypatch.setattr(model_queue.time, "sleep", waits.append)
    redis = SimpleNamespace(incr=Mock(return_value=3), eval=Mock(side_effect=["2", "0"]))
    monkeypatch.setattr(model_queue, "blocking_redis", redis)
    model_queue.wait_blocking(_call(background=True))
    assert waits == [model_queue.ASK_SECONDS]
    assert redis.eval.call_args.args[0] == model_queue.TAKE_TURN


@pytest.mark.parametrize("ending", [asyncio.CancelledError(), RedisError("down")])
async def test_a_call_that_stops_waiting_frees_its_place(
    monkeypatch: pytest.MonkeyPatch, ending: BaseException
) -> None:
    redis = SimpleNamespace(
        incr=AsyncMock(return_value=1),
        eval=AsyncMock(side_effect=ending),
        zrem=AsyncMock(side_effect=RedisError),
    )
    monkeypatch.setattr(model_queue, "redis", redis)
    with pytest.raises(type(ending)):
        await model_queue.wait(_call())
    redis.zrem.assert_awaited_once()
