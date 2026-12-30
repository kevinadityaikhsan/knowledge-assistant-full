"""MongoDB client, collections and indexes."""

from pymongo import ASCENDING, DESCENDING, AsyncMongoClient

from knowledge_assistant.settings import settings
from knowledge_assistant.shared.time import now

# A restart is waited out, while a longer outage is answered before the reader gives up.
client: AsyncMongoClient = AsyncMongoClient(
    settings.mongodb_uri, tz_aware=True, serverSelectionTimeoutMS=10_000
)
db = client[settings.mongodb_db]

users = db.users
auth_sessions = db.auth_sessions
chatrooms = db.chatrooms
messages = db.messages
documents = db.documents
conflicts = db.conflicts
spaces = db.spaces
groups = db.groups
# Lineage: each run of a step, each model answer a run rests on, and each judgment made of one.
activities = db.activities
answers = db.answers
decisions = db.decisions


async def ensure_indexes() -> None:
    for collection, description in (
        (spaces, "Shared documents without a custom knowledge space"),
        (groups, "Users without a custom group"),
    ):
        await collection.create_index("name_key", unique=True)
        await collection.update_one(
            {"_id": "default"},
            {
                "$setOnInsert": {
                    "name": "Default",
                    "name_key": "default",
                    "description": description,
                    "created_at": now(),
                    "updated_at": now(),
                }
            },
            upsert=True,
        )
    await activities.create_index(
        [("subject.document", ASCENDING), ("round", ASCENDING), ("started_at", ASCENDING)]
    )
    await activities.create_index("subject.space")
    await answers.create_index([("request", ASCENDING), ("at", DESCENDING)])
    await answers.create_index("activities")
    await decisions.create_index("activity")
    await decisions.create_index("subject.documents")
    await users.create_index("email", unique=True)
    await auth_sessions.create_index("token_hash", unique=True)
    await auth_sessions.create_index("previous_hash")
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
        [("chatroom_id", ASCENDING), ("created_at", DESCENDING), ("_id", DESCENDING)],
        name="message_visualization_order",
        partialFilterExpression={"visualization.activities": {"$exists": True}},
    )
    await messages.create_index(
        [("visualization_root_id", ASCENDING), ("created_at", DESCENDING), ("_id", DESCENDING)],
        name="message_visualization_family",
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
    await conflicts.create_index([("status", ASCENDING), ("found_at", DESCENDING)])
    await conflicts.create_index("document_ids")
