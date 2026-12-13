"""Chatroom and message representations returned by the API."""

from knowledge_assistant.documents.citations import citation_out
from knowledge_assistant.shared.time import iso
from knowledge_assistant.usage.pricing import usage_out


def chatroom_out(chatroom: dict) -> dict:
    return {
        "id": str(chatroom["_id"]),
        "title": chatroom["title"],
        "section_id": chatroom.get("section_id"),
        "space_ids": chatroom["space_ids"],
        "documents": chatroom.get("documents", []),
        "usage": usage_out(chatroom["usage"]),
        "created_at": iso(chatroom["created_at"]),
        "updated_at": iso(chatroom["updated_at"]),
        "last_message_at": iso(chatroom["last_message_at"]),
    }


# The stored fields message_out() reads, which history reads exactly.
MESSAGE_FIELDS = (
    "chatroom_id",
    "role",
    "content",
    "created_at",
    "status",
    "space_ids",
    "language",
    "citations",
    "usage",
    "latency",
    "reasoning_effort",
    "feedback",
    "suggestions",
    "parts",
    "user_message_id",
    "visualization_parent_id",
    "visualization_root_id",
    "visualization_error",
    "visualization.activities.id",
    "proofs",
)


def message_out(message: dict, document_statuses: dict[str, str]) -> dict:
    out = {
        "id": str(message["_id"]),
        "chatroom_id": str(message["chatroom_id"]),
        "role": message["role"],
        "content": message["content"],
        "created_at": iso(message["created_at"]),
    }
    if message["role"] == "assistant":
        out |= {
            "status": message["status"],
            "space_ids": message["space_ids"],
            "language": message["language"],
            "citations": [
                citation_out(c, document_statuses.get(c["document_id"], "deleted"))
                for c in message["citations"]
            ],
            "usage": usage_out(message["usage"]),
            "latency": message["latency"],
            "reasoning_effort": message.get("reasoning_effort"),
            "feedback": message["feedback"],
            "suggestions": message.get("suggestions", []),
            "parts": message.get("parts", []),
            "proofs": message.get("proofs"),
            "user_message_id": message.get("user_message_id"),
            "visualization_parent_id": message.get("visualization_parent_id"),
            "visualization_root_id": message.get("visualization_root_id"),
            "visualization_id": str(message["_id"])
            if message.get("visualization", {}).get("activities")
            else None,
            "visualization_error": None
            if message.get("visualization", {}).get("activities")
            else message.get("visualization_error"),
        }
    return out
