"""Usage totals per user from assistant messages, and the daily cost limit."""

from datetime import datetime

from bson import ObjectId

from knowledge_assistant.clients.mongo import chatrooms, messages
from knowledge_assistant.metrics import RATE_LIMITED
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import iso, jakarta_day_start, jakarta_next_midnight
from knowledge_assistant.usage.pricing import zero_usage


async def usage_by_user(user_ids: list[ObjectId], since: datetime | None = None) -> dict:
    """Returns {user_id: {input_tokens, output_tokens, cost_usd}}, including deleted chatrooms."""
    match: dict = {"user_id": {"$in": user_ids}, "role": "assistant"}
    if since:
        match["created_at"] = {"$gte": since}
    pipeline = [
        {"$match": match},
        {
            "$group": {
                "_id": "$user_id",
                "input_tokens": {"$sum": "$usage.input_tokens"},
                "output_tokens": {"$sum": "$usage.output_tokens"},
                "cost_usd": {"$sum": "$usage.cost_usd"},
            }
        },
    ]
    totals = {user_id: zero_usage() for user_id in user_ids}
    async for row in await messages.aggregate(pipeline):
        user_id = row.pop("_id")
        totals[user_id] = {**row, "cost_usd": round(row["cost_usd"], 6)}
    return totals


async def usage_today(user_id: ObjectId) -> dict:
    return (await usage_by_user([user_id], jakarta_day_start()))[user_id]


async def bill_answer(message_id: ObjectId, chatroom_id: ObjectId, usage: dict) -> None:
    """Adds a later call's usage to its answer, which account totals and the daily cap add up."""
    change = {"$inc": {f"usage.{key}": value for key, value in usage.items()}}
    await messages.update_one({"_id": message_id}, change)
    await chatrooms.update_one({"_id": chatroom_id}, change)


def daily_limit(user: dict) -> float | None:
    """The account's daily cost limit in USD, which is None for an admin."""
    if user["role"] == "admin":
        return None
    own = user["daily_cost_limit_usd"]
    return settings.user_daily_cost_limit_usd if own is None else own


async def check_daily_cap(user: dict) -> None:
    limit = daily_limit(user)
    if limit is not None and (await usage_today(user["_id"]))["cost_usd"] >= limit:
        RATE_LIMITED.labels(scope="daily_cost").inc()
        raise ApiError(
            429,
            "DAILY_COST_LIMIT_REACHED",
            "Daily limit reached. It resets at 00:00 WIB.",
            {"limit_usd": limit, "resets_at": iso(jakarta_next_midnight())},
        )
