"""MongoDB client, collections and indexes."""

from pymongo import ASCENDING, DESCENDING, AsyncMongoClient

from knowledge_assistant.settings import settings

client: AsyncMongoClient = AsyncMongoClient(settings.mongodb_uri, tz_aware=True)
db = client[settings.mongodb_db]

users = db.users
auth_sessions = db.auth_sessions
chatrooms = db.chatrooms
messages = db.messages
documents = db.documents
conflicts = db.conflicts


async def ensure_indexes() -> None:
    await users.create_index("email", unique=True)
    await auth_sessions.create_index("token_hash", unique=True)
    await auth_sessions.create_index("expires_at", expireAfterSeconds=0)
    await chatrooms.create_index(
        [
            ("user_id", ASCENDING),
            ("deleted_at", ASCENDING),
            ("updated_at", DESCENDING),
            ("_id", DESCENDING),
        ]
    )
    await chatrooms.create_index(
        [
            ("user_id", ASCENDING),
            ("deleted_at", ASCENDING),
            ("section_id", ASCENDING),
            ("updated_at", DESCENDING),
            ("_id", DESCENDING),
        ]
    )
    await messages.create_index(
        [("chatroom_id", ASCENDING), ("created_at", DESCENDING), ("_id", DESCENDING)]
    )
    await messages.create_index([("user_id", ASCENDING), ("created_at", ASCENDING)])
    await messages.create_index(
        [("chatroom_id", ASCENDING), ("run_id", ASCENDING)],
        partialFilterExpression={"run_id": {"$type": "string"}},
    )
    await messages.create_index([("memory_job.status", ASCENDING), ("created_at", ASCENDING)])
    await messages.create_index(
        [("chatroom_id", ASCENDING), ("visualization.updated_at", DESCENDING)],
        name="message_visualizations",
        partialFilterExpression={"visualization.activities": {"$exists": True}},
    )
    await messages.create_index(
        [("feedback.rating", ASCENDING), ("feedback.at", DESCENDING)],
        partialFilterExpression={"role": "assistant", "feedback.rating": {"$exists": True}},
    )
    await documents.create_index(
        [("space_id", ASCENDING), ("filename_key", ASCENDING), ("status", ASCENDING)]
    )
    await documents.create_index(
        [("space_id", ASCENDING), ("filename_key", ASCENDING)],
        name="one_indexing_version",
        unique=True,
        partialFilterExpression={"status": {"$in": ["queued", "processing"]}},
    )
    await documents.create_index([("status", ASCENDING), ("processing.queued_at", ASCENDING)])
    await documents.create_index([("uploaded_by.user_id", ASCENDING), ("status", ASCENDING)])
    await documents.create_index([("replaced_by", ASCENDING), ("replaced_at", DESCENDING)])
    await conflicts.create_index("key", unique=True)
    await conflicts.create_index([("space_id", ASCENDING), ("status", ASCENDING)])
