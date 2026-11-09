import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from knowledge_assistant.auth import passwords


async def test_password_work_leaves_the_event_loop_free_and_stays_serial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started, release = threading.Event(), threading.Event()
    active = maximum = 0

    def hash_(value: str) -> str:
        nonlocal active, maximum
        active += 1
        maximum = max(active, maximum)
        started.set()
        assert release.wait(3)
        active -= 1
        return f"hash:{value}"

    with ThreadPoolExecutor(max_workers=1) as worker:
        monkeypatch.setattr(passwords, "_password_worker", worker)
        monkeypatch.setattr(
            passwords, "_hasher", SimpleNamespace(hash=hash_, verify=lambda *_: True)
        )
        first = asyncio.create_task(passwords.hash_password("one"))
        assert await asyncio.to_thread(started.wait, 2)
        second = asyncio.create_task(passwords.hash_password("two"))
        await asyncio.sleep(0)
        assert not first.done() and maximum == 1
        release.set()
        assert await asyncio.gather(first, second) == ["hash:one", "hash:two"]
        assert await passwords.verify_password("value", "stored")
        assert not await passwords.verify_password("value", None)
    assert maximum == 1
