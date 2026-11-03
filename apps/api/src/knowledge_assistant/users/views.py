"""User representations returned by the API."""

from knowledge_assistant.shared.time import iso


def user_out(user: dict) -> dict:
    return {
        "id": str(user["_id"]),
        "email": user["email"],
        "name": user["name"],
        "department": user["department"],
        "role": user["role"],
        "must_change_password": user["must_change_password"],
        "created_at": iso(user["created_at"]),
    }


def user_admin_out(user: dict, usage_today: dict, usage_total: dict) -> dict:
    return {
        **user_out(user),
        "is_active": user["is_active"],
        "usage_today": {"cost_usd": usage_today["cost_usd"]},
        "usage_total": usage_total,
    }
