"""Conversation memory per chatroom: a rolling summary of older turns plus the recent turns.

The analysis step reads it to resolve follow-ups. Recent turns go in word for word, with long
answers cut; once FOLD_AFTER turns sit outside the summary, a background step folds all but the
last RECENT_TURNS into it, so the prompt stays bounded however long the chat runs.
"""

import logging
import re

from bson import ObjectId

from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.clients.mongo import chatrooms, messages
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)

RECENT_TURNS = 2
FOLD_AFTER = 5
ANSWER_CHARS = 800
# Recent messages kept when folding falls behind, so the prompt stays bounded.
MAX_RECENT_MESSAGES = 2 * FOLD_AFTER

MARKERS = re.compile(r"\s*\[\d+\]")

SUMMARIZE_SYSTEM = """You keep the memory of a chat between an employee and a company knowledge
assistant. Update the summary with the new exchanges. Keep only what later questions may build on:
- facts the user gave about themselves and their situation (role, grade, department, dates, places,
  amounts);
- what the user is trying to get done;
- answers already given, with the names of the documents they came from.
Drop greetings, repetition and anything left unresolved. Write at most 120 words of short bullet
points, in the language of the chat. Reply with the summary only."""


def empty_memory() -> dict:
    return {"summary": "", "through": None}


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


async def _unsummarized(chatroom_id: ObjectId, through: object) -> list[dict]:
    query: dict = {"chatroom_id": chatroom_id}
    if through is not None:
        query["created_at"] = {"$gt": through}
    return await messages.find(query).sort("created_at", 1).to_list()


async def recall(chatroom: dict) -> tuple[str, list[tuple[str, str]]]:
    """The summary and the messages after it, for the analysis step."""
    memory = chatroom["memory"]
    recent = await _unsummarized(chatroom["_id"], memory["through"])
    return memory["summary"], [compact(m) for m in recent[-MAX_RECENT_MESSAGES:]]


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
    """Folds all but the last RECENT_TURNS into the summary once FOLD_AFTER turns are outside it."""
    try:
        chatroom = await chatrooms.find_one({"_id": chatroom_id})
        memory = chatroom["memory"]
        turns = split_turns(await _unsummarized(chatroom_id, memory["through"]))
        if len(turns) < FOLD_AFTER:
            return
        older = turns[:-RECENT_TURNS]
        tracker = UsageTracker()
        summary = await _summarize(memory["summary"], older, tracker)
        # Matching the old position makes a concurrent fold of the same turns a no-op.
        await chatrooms.update_one(
            {"_id": chatroom_id, "memory.through": memory["through"]},
            {
                "$set": {"memory": {"summary": summary, "through": older[-1][-1]["created_at"]}},
                "$inc": {f"usage.{key}": value for key, value in tracker.totals().items()},
            },
        )
    except Exception:
        logger.exception("Folding the memory of chatroom %s failed", chatroom_id)
