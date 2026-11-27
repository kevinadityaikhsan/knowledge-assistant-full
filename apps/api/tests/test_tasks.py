"""Work that must finish despite repeated cancellation of its caller."""

import asyncio

import anyio
import pytest

from knowledge_assistant.shared.tasks import finish


async def cancelled_twice(cleanup: object) -> list[str]:
    done: list[str] = []
    started = asyncio.Event()

    async def work() -> None:
        try:
            started.set()
            await asyncio.sleep(10)
        finally:
            await cleanup(done)

    task = asyncio.create_task(work())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    return done


async def test_a_second_cancellation_cuts_an_anyio_shield_but_not_finish() -> None:
    async def shielded(done: list[str]) -> None:
        with anyio.CancelScope(shield=True):
            await asyncio.sleep(0.1)
            done.append("saved")

    async def finished(done: list[str]) -> None:
        async def save() -> None:
            await asyncio.sleep(0.1)
            done.append("saved")

        await finish(save())

    assert await cancelled_twice(shielded) == []
    assert await cancelled_twice(finished) == ["saved"]


async def test_work_that_fails_after_a_cancellation_logs_its_error_and_raises_the_cancellation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def failing() -> None:
        await asyncio.sleep(0.05)
        raise RuntimeError("storage unavailable")

    async def caller() -> None:
        await finish(failing())

    task = asyncio.create_task(caller())
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "storage unavailable" in caplog.text


async def test_uncancelled_work_returns_its_result_or_raises_its_error() -> None:
    async def value() -> int:
        return 7

    async def broken() -> None:
        raise ValueError("bad")

    assert await finish(value()) == 7
    with pytest.raises(ValueError, match="bad"):
        await finish(broken())
