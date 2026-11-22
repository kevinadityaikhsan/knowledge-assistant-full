"""User representations returned by the API."""

from knowledge_assistant.auth.views import user_out


def user_admin_out(user: dict, usage_today: dict, usage_total: dict) -> dict:
    return {
        **user_out(user),
        "is_active": user["is_active"],
        "usage_today": {"cost_usd": usage_today["cost_usd"]},
        "usage_total": usage_total,
    }
