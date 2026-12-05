"""Chatroom ownership, persistence and the one-answer-at-a-time lock."""

from typing import Annotated

from bson import ObjectId
from bson.errors import InvalidId
from pydantic import StringConstraints

from knowledge_assistant.chat.memory import empty_memory
from knowledge_assistant.chat.titles import DEFAULT_TITLE
from knowledge_assistant.clients.mongo import chatrooms, messages, users
from knowledge_assistant.shared.errors import not_found
from knowledge_assistant.shared.time import now
from knowledge_assistant.usage.pricing import zero_usage


async def get_owned_chatroom(chatroom_id: str, user: dict) -> dict:
    try:
        chatroom = await chatrooms.find_one(
            {"_id": ObjectId(chatroom_id), "user_id": user["_id"], "deleted_at": None}
        )
    except InvalidId:
        chatroom = None
    if chatroom is None:
        raise not_found()
    return {**chatroom, "section_id": current_section(chatroom, user)}


async def completed_answer(message_id: str, user: dict) -> dict:
    """A completed answer in one of the user's open chats."""
    try:
        message = await messages.find_one(
            {
                "_id": ObjectId(message_id),
                "user_id": user["_id"],
                "role": "assistant",
                "status": "completed",
            },
            {"chatroom_id": 1, "content": 1, "citations": 1, "proofs": 1},
        )
    except InvalidId:
        message = None
    if message is None:
        raise not_found()
    await get_owned_chatroom(str(message["chatroom_id"]), user)
    return message


async def create_chatroom(
    user: dict, title: str | None, space_ids: list[str], scope: list[dict] | None = None
) -> dict:
    """`scope` limits answers to some documents: their ids and filenames."""
    title = title.strip() if title else ""
    chatroom = {
        "user_id": user["_id"],
        "title": title or DEFAULT_TITLE,
        "title_source": "user" if title else "auto",
        "space_ids": space_ids,
        "documents": scope or [],
        "memory": empty_memory(),
        "usage": zero_usage(),
        "created_at": now(),
        "updated_at": now(),
        "last_message_at": None,
        "deleted_at": None,
        "section_id": None,
    }
    result = await chatrooms.insert_one(chatroom)
    return {**chatroom, "_id": result.inserted_id}


async def delete_chatroom(chatroom: dict) -> None:
    """Hides the owned chat while retaining its transcript and usage."""
    await chatrooms.update_one(
        {"_id": chatroom["_id"], "user_id": chatroom["user_id"], "deleted_at": None},
        {"$set": {"deleted_at": now()}},
    )


async def chat_language(user: dict) -> str:
    """The language of the user's suggested questions, set or else that of their latest answer."""
    if user["suggestion_language"] != "auto":
        return user["suggestion_language"]
    latest = await messages.find_one(
        {"user_id": user["_id"], "role": "assistant"},
        {"language": 1},
        sort=[("created_at", -1)],
    )
    return latest["language"] if latest else "en"


SectionId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{24}$")]


def section_ids(user: dict) -> list[str]:
    return [section["id"] for section in user.get("chat_sections", [])]


def current_section(chatroom: dict, user: dict) -> str | None:
    section = chatroom.get("section_id")
    return section if section in section_ids(user) else None


async def has_section(user: dict, section_id: str) -> bool:
    return bool(
        await users.find_one({"_id": user["_id"], "chat_sections.id": section_id}, {"_id": 1})
    )
