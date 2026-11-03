"""How much of a question the documents covered, judged after the answer is saved, so admins can
see what the knowledge spaces are missing. Its cost counts toward the chatroom, as the memory fold's
does, not toward the user's daily limit."""

import logging
from typing import Literal

from bson import ObjectId
from pydantic import BaseModel, Field

from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.clients.mongo import chatrooms, messages
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)

COVERAGE_SYSTEM = """You read a question and the answer an assistant gave from company documents.
Say how much of the question the documents covered:
- full: the answer covers every part of the question;
- partial: the answer covers part and says the documents don't cover the rest;
- none: the answer says the documents don't cover the question.
Name what the documents didn't cover in a few words, in English; leave it empty when nothing."""


class Coverage(BaseModel):
    level: Literal["full", "partial", "none"]
    missing: str = Field(description="What the documents didn't cover, in a few words, or empty.")


async def check_coverage(
    chatroom_id: ObjectId, message_id: ObjectId, question: str, answer: str
) -> None:
    """Stores the coverage on the answer; a failure only leaves it unset."""
    tracker = UsageTracker()
    try:
        model = chat_model("coverage").with_structured_output(Coverage, method="json_schema")
        result: Coverage = await model.ainvoke(
            [("system", COVERAGE_SYSTEM), ("human", f"Question: {question}\n\nAnswer: {answer}")],
            config={"callbacks": [tracker]},
        )
    except Exception:
        logger.warning("Checking the coverage of %s failed", message_id, exc_info=True)
        return
    coverage = {"level": result.level, "missing": result.missing.strip() or None}
    await messages.update_one({"_id": message_id}, {"$set": {"coverage": coverage}})
    await chatrooms.update_one(
        {"_id": chatroom_id},
        {"$inc": {f"usage.{key}": value for key, value in tracker.totals().items()}},
    )
