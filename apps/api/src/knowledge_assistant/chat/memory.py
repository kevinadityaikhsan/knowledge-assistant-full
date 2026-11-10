"""Conversation memory per chatroom: a rolling summary of older turns plus the recent turns.

The analysis step reads it to resolve follow-ups. Recent turns go in word for word, with long
answers cut; once FOLD_AFTER turns sit outside the summary, a background step folds all but the
last RECENT_TURNS into it, so the prompt stays bounded however long the chat runs.
"""

import asyncio
import logging
import re

from bson import ObjectId
from pymongo.asynchronous.cursor import AsyncCursor

from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.clients.mongo import chatrooms, messages
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)

RECENT_TURNS = 2
FOLD_AFTER = 5
ANSWER_CHARS = 800
# Recent messages kept when folding falls behind, so the prompt stays bounded.
MAX_RECENT_MESSAGES = 2 * FOLD_AFTER
FOLD_BATCH_MESSAGES = 2 * (FOLD_AFTER + RECENT_TURNS) + 1
_folds: dict[ObjectId, asyncio.Task[None]] = {}
_requested: set[ObjectId] = set()

MARKERS = re.compile(r"\s*\[\d+\]")

SUMMARIZE_SYSTEM = """You keep the memory of a chat between an employee and a company knowledge
assistant. Update the summary with the new exchanges. Keep only what later questions may build on:
- facts the user gave about themselves and their situation (role, grade, department, dates, places,
  amounts);
- what the user is trying to get done;
- answers already given, with the names of the documents they came from;
- unresolved questions, current constraints and open tasks, labelled as unresolved or assumptions.
Drop greetings and repetition. Write at most 160 words of short bullet
points, in the language of the chat. Reply with the summary only."""


def empty_memory() -> dict:
    return {"summary": "", "through": None, "through_id": None}


def compact(message: dict) -> tuple[str, str]:
    """A message as the analysis reads it: answers without citation markers, cut to ANSWER_CHARS."""
    if message["role"] == "user":
        return "human", message["content"]
    text = " ".join(MARKERS.sub("", message["content"]).split())
    if len(text) > ANSWER_CHARS:
        text = text[:ANSWER_CHARS].rsplit(" ", 1)[0] + " …"
    return "ai", text


def split_turns(found: list[dict]) -> list[list[dict]]:
    """Messages grouped into turns, each starting with a user message."""
    turns: list[list[dict]] = []
    for message in found:
        if message["role"] == "user" or not turns:
            turns.append([])
        turns[-1].append(message)
    return turns


def _unsummarized(chatroom: dict) -> AsyncCursor[dict]:
    memory = chatroom["memory"]
    query: dict = {"chatroom_id": chatroom["_id"]}
    if memory["through"] is not None:
        if memory.get("through_id") is not None:
            query["$or"] = [
                {"created_at": {"$gt": memory["through"]}},
                {"created_at": memory["through"], "_id": {"$gt": memory["through_id"]}},
            ]
        else:
            # A timestamp alone includes its boundary so equal-time messages remain available.
            query["created_at"] = {"$gte": memory["through"]}
    return messages.find(query, {"created_at": 1, "role": 1, "content": 1})


async def recall(chatroom: dict) -> tuple[str, list[tuple[str, str]]]:
    """The summary and the messages after it, for the analysis step."""
    memory = chatroom["memory"]
    recent = await (
        _unsummarized(chatroom)
        .sort([("created_at", -1), ("_id", -1)])
        .limit(MAX_RECENT_MESSAGES)
        .to_list()
    )
    return memory["summary"], [compact(m) for m in reversed(recent)]


async def _summarize(summary: str, turns: list[list[dict]], tracker: UsageTracker) -> str:
    lines = []
    for turn in turns:
        for message in turn:
            role, text = compact(message)
            lines.append(f"{'User' if role == 'human' else 'Assistant'}: {text}")
    prompt = f"Summary so far:\n{summary or '(none)'}\n\nNew exchanges:\n" + "\n".join(lines)
    message = await chat_model("summarize").ainvoke(
        [("system", SUMMARIZE_SYSTEM), ("human", prompt)], config={"callbacks": [tracker]}
    )
    return message.text.strip()


async def fold(chatroom_id: ObjectId) -> None:
    """Coalesces triggers per room while the worker folds bounded prefixes into its summary."""
    _requested.add(chatroom_id)
    if chatroom_id in _folds:
        return
    task = asyncio.create_task(_fold(chatroom_id))
    _folds[chatroom_id] = task
    await asyncio.shield(task)


async def _fold(chatroom_id: ObjectId) -> None:
    try:
        while True:
            _requested.discard(chatroom_id)
            chatroom = await chatrooms.find_one({"_id": chatroom_id})
            if chatroom is None:
                return
            memory = chatroom["memory"]
            turns = split_turns(
                await _unsummarized(chatroom)
                .sort([("created_at", 1), ("_id", 1)])
                .limit(FOLD_BATCH_MESSAGES)
                .to_list()
            )
            if len(turns) < FOLD_AFTER:
                if chatroom_id in _requested:
                    continue
                return
            # Two trailing turns keep a partial final turn outside the summarized prefix.
            older = turns[:-RECENT_TURNS]
            tracker = UsageTracker()
            try:
                summary = await _summarize(memory["summary"], older, tracker)
            finally:
                await chatrooms.update_one(
                    {"_id": chatroom_id},
                    {"$inc": {f"usage.{key}": value for key, value in tracker.totals().items()}},
                )
            await chatrooms.update_one(
                {
                    "_id": chatroom_id,
                    "memory.through": memory["through"],
                    "memory.through_id": memory.get("through_id"),
                },
                {
                    "$set": {
                        "memory": {
                            "summary": summary,
                            "through": older[-1][-1]["created_at"],
                            "through_id": older[-1][-1]["_id"],
                        }
                    }
                },
            )
    except Exception:
        logger.exception("Folding the memory of chatroom %s failed", chatroom_id)
    finally:
        if _folds.get(chatroom_id) is asyncio.current_task():
            _folds.pop(chatroom_id)
            _requested.discard(chatroom_id)
