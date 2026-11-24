"""User representations returned by the API."""

from knowledge_assistant.auth.views import user_out
from knowledge_assistant.usage.totals import daily_limit


def account_out(user: dict) -> dict:
    """An account as admins manage it; a null limit uses the shared default."""
    return {
        **user_out(user),
        "is_active": user["is_active"],
        "daily_cost_limit_usd": user["daily_cost_limit_usd"],
    }


def user_admin_out(user: dict, usage_today: dict, usage_total: dict) -> dict:
    return {
        **account_out(user),
        "usage_today": {"cost_usd": usage_today["cost_usd"], "limit_usd": daily_limit(user)},
        "usage_total": usage_total,
    }
