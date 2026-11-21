"""Chatroom and message representations returned by the API."""

from knowledge_assistant.shared.time import iso


def chatroom_out(chatroom: dict) -> dict:
    return {
        "id": str(chatroom["_id"]),
        "title": chatroom["title"],
        "section_id": chatroom.get("section_id"),
        "space_ids": chatroom["space_ids"],
        "documents": chatroom.get("documents", []),
        "usage": chatroom["usage"],
        "created_at": iso(chatroom["created_at"]),
        "updated_at": iso(chatroom["updated_at"]),
        "last_message_at": iso(chatroom["last_message_at"]),
    }


def citation_out(citation: dict, document_status: str = "indexed") -> dict:
    return {
        "n": citation["n"],
        "document_id": citation["document_id"],
        "filename": citation["filename"],
        "page_start": citation["page_start"],
        "page_end": citation["page_end"],
        "snippet": citation["snippet"],
        "document_status": document_status,
        **{key: citation[key] for key in ("worksheet", "cell_range") if citation.get(key)},
    }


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
            "usage": message["usage"],
            "latency": message["latency"],
            "reasoning_effort": message.get("reasoning_effort"),
            "feedback": message["feedback"],
            "suggestions": message.get("suggestions", []),
            "parts": message.get("parts", []),
            "visualization_parent_id": message.get("visualization_parent_id"),
            "visualization_id": str(message["_id"])
            if message.get("visualization", {}).get("activities")
            else None,
            "visualization_error": None
            if message.get("visualization", {}).get("activities")
            else message.get("visualization_error"),
        }
    return out
