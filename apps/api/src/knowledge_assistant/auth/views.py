"""The account as its owner sees it."""

from knowledge_assistant.shared.time import iso


def user_out(user: dict) -> dict:
    return {
        "id": str(user["_id"]),
        "email": user["email"],
        "name": user["name"],
        "group_id": user["group_id"],
        "role": user["role"],
        "must_change_password": user["must_change_password"],
        "suggestion_language": user["suggestion_language"],
        "created_at": iso(user["created_at"]),
    }
