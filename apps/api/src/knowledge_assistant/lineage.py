"""What a derived item is traced by: the activity that made it, its answers and decisions."""

import hashlib
import inspect
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, NamedTuple

from pymongo import DESCENDING

from knowledge_assistant.clients.embedding import embed_documents, embed_query
from knowledge_assistant.clients.mongo import activities, answers, decisions, documents
from knowledge_assistant.shared.time import now
from knowledge_assistant.usage.tracker import UsageTracker

# The activity whose writes are under way, set once for each step that runs.
_ACTIVITY: ContextVar[str | None] = ContextVar("activity", default=None)


def _code_version() -> str:
    """A digest of the package's source files, which changes with any line of the code."""
    root = Path(__file__).parent
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


CODE_VERSION = _code_version()


def current() -> str | None:
    """The id of the activity under way, or None outside every activity."""
    return _ACTIVITY.get()


def activity() -> str:
    """The id of the activity whose write this is, which every derived item points to."""
    if (found := _ACTIVITY.get()) is None:
        raise RuntimeError("An item was written outside any activity, so its lineage would stop.")
    return found


@contextmanager
def acting(activity_id: str) -> Iterator[None]:
    """Writes made inside belong to this activity, its child tasks' writes included."""
    token = _ACTIVITY.set(activity_id)
    try:
        yield
    finally:
        _ACTIVITY.reset(token)


@asynccontextmanager
async def recorded(subject: dict, name: str, **fields: Any) -> AsyncIterator[dict]:
    """Runs a step as an activity, recorded before its first write and completed at its end."""
    record = {"_id": uuid.uuid4().hex, "subject": subject, "name": name, "code": CODE_VERSION}
    record |= {"started_at": now(), **fields}
    # The record exists before any item points to it, so no line can stop at a missing activity.
    await activities.insert_one(record)
    ended: dict = {}
    clock = time.perf_counter()
    try:
        with acting(record["_id"]):
            yield ended
    except BaseException as error:
        # A cancelled step ends unfinished too, which its record says rather than reading as done.
        ended.setdefault("error", f"{type(error).__name__}: {error}")
        raise
    finally:
        ended["duration_ms"] = round((time.perf_counter() - clock) * 1000)
        # Models a step noted while it ran stay beside those its tracker saw.
        agents = ended.pop("agents", [])
        change = {"$set": ended, "$addToSet": {"agents": {"$each": agents}}}
        await activities.update_one({"_id": record["_id"]}, change)


async def embedded(inputs: list[str], titles: list[str] | None = None) -> list[list[float]]:
    """Document vectors, the model that made them named among the activity's agents."""
    vectors, model = await embed_documents(inputs, titles)
    if model is not None:
        # The run names the model as an agent and as its vectors' maker, which one space shares.
        named = {"agents": model, "vectors": model}
        await activities.update_one({"_id": activity()}, {"$addToSet": named})
    return vectors


def tracked(tracker: UsageTracker) -> dict:
    """What a run spent and asked, as its activity record keeps it."""
    found = tracker.totals()
    if tracker.refused:
        found["refused"] = tracker.refused
    if tracker.models:
        found["agents"] = sorted(tracker.models)
    return found


async def queried(text: str, space_ids: list[str]) -> list[float]:
    """A query's vector, refused unless the spaces' published vectors come from its model."""
    vector, model = await embed_query(text)
    query = {"space_id": {"$in": space_ids}, "status": "indexed"}
    published = [str(found) for found in await documents.distinct("_id", query)]
    # The spaces' entities are searched by their vectors too, which their refresh runs name.
    entities = {"subject.space": {"$in": space_ids}, "name": "entities"}
    made = {"$or": [{"subject.document": {"$in": published}}, entities]}
    stored = await activities.distinct("vectors", made)
    if stray := set(stored) - {model}:
        raise RuntimeError(
            f"The query's vector comes from {model} and the spaces' vectors from {sorted(stray)}, "
            "so the spaces are indexed again with one model before they are searched."
        )
    return vector


async def answered(request: str, task: str, model: str, asked: Any, tries: list) -> str:
    """Keeps a model's answer with the tries its checks judged before it, and returns its id."""
    found = {"_id": uuid.uuid4().hex, "request": request, "task": task, "model": model}
    # The input is held as sent where it is text, and by its digest where it is a picture.
    found |= {"asked": asked, "answer": tries[-1], "tries": tries}
    found |= {"activities": [activity()], "at": now()}
    await answers.insert_one(found)
    return found["_id"]


async def reused[T](
    request: str, accept: Callable[[Any], T | Awaitable[T]]
) -> tuple[T, str] | None:
    """The newest kept answer to the request that `accept` takes, with its id, or None."""
    running = activity()
    async for found in answers.find({"request": request}).sort("at", DESCENDING):
        try:
            value = accept(found["answer"])
            if inspect.isawaitable(value):
                value = await value
        except ValueError:
            # An answer that today's checks refuse stays for the items made from it, and is skipped.
            continue
        await answers.update_one({"_id": found["_id"]}, {"$addToSet": {"activities": running}})
        # The run rests on the model that made the answer as much as one that asked it afresh.
        await activities.update_one({"_id": running}, {"$addToSet": {"agents": found["model"]}})
        return value, found["_id"]
    return None


async def forgotten(ran: list[str]) -> None:
    """Removes these runs and their decisions, and the answers nothing else rests on."""
    await decisions.delete_many({"activity": {"$in": ran}})
    await answers.update_many({"activities": {"$in": ran}}, {"$pull": {"activities": {"$in": ran}}})
    await answers.delete_many({"activities": {"$size": 0}})
    await activities.delete_many({"_id": {"$in": ran}})


class Decision(NamedTuple):
    """A judgment that turns model answers into an outcome by a stated cutoff."""

    subject: dict
    rests_on: list[dict]
    value: Any
    cutoff: Any
    outcome: Any


def answer_of(answer: str, question: str) -> dict:
    """A reference to one question of a kept answer, which a decision rests on."""
    return {"answer": answer, "question": question}


async def decided(found: list[Decision]) -> None:
    """Records each decision of the activity under way beside what it judged."""
    if found:
        made = {"activity": activity(), "at": now()}
        await decisions.insert_many([decision._asdict() | made for decision in found])
