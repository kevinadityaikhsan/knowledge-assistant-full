"""Work that runs to its end however often its caller is cancelled."""

import asyncio
import logging
from collections.abc import Awaitable

logger = logging.getLogger(__name__)


async def finish[T](work: Awaitable[T]) -> T:
    """The work's result once it ends, with any cancellation of the caller raised after it."""
    task = asyncio.ensure_future(work)
    cancelled = False
    while not task.done():
        try:
            await asyncio.wait((task,))
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        if not task.cancelled() and (error := task.exception()):
            logger.error("Work failed after its caller was cancelled", exc_info=error)
        raise asyncio.CancelledError
    return task.result()
