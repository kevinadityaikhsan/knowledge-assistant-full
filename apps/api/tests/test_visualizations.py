"""Owned UI state, source retirement and saved-answer publication."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI
from pydantic import ValidationError

from knowledge_assistant.auth.deps import current_user
from knowledge_assistant.chat import stream
from knowledge_assistant.shared.errors import ApiError, install_error_handlers
from knowledge_assistant.shared.time import iso, now
from knowledge_assistant.visualizations import router, service
from knowledge_assistant.visualizations.generate import activity
from knowledge_assistant.visualizations.models import ControlState, UiCode

SOURCE = {
    "n": 1,
    "document_id": str(ObjectId()),
    "filename": "Revenue.pdf",
    "chunk_id": "c",
    "page_start": 1,
    "page_end": 1,
    "text": "Revenue: 12 USD.",
}


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    user = {"_id": ObjectId()}
    room = {"_id": ObjectId(), "user_id": user["_id"], "space_ids": ["finance"], "documents": []}
    visual = service.stored(
        {
            "title": "Revenue",
            "activities": [
                activity(
                    {
                        "id": "call",
                        "name": "generateSandboxedUi",
                        "args": {"html": "<head></head><body>12 USD [1]</body>"},
                    }
                )
            ],
            "view": {"state": {}},
        },
        [SOURCE],
    )
    message_id = ObjectId()
    message = {
        "_id": message_id,
        "user_id": user["_id"],
        "chatroom_id": room["_id"],
        "role": "assistant",
        "status": "completed",
        "visualization_root_id": str(message_id),
        "visualization": visual,
        "visualization_sources": [SOURCE],
    }
    state = SimpleNamespace(user=user, room=room, message=message, active=True, race=False)

    async def find_one(query: dict, *args: object, **kwargs: object) -> dict | None:
        return (
            deepcopy(message)
            if query.get("user_id") == user["_id"] and query.get("_id") == message["_id"]
            else None
        )

    async def update_one(query: dict, update: dict) -> SimpleNamespace:
        if state.race or query["visualization.revision"] != message["visualization"]["revision"]:
            return SimpleNamespace(modified_count=0)
        for key, value in update["$set"].items():
            message["visualization"][key.split(".")[1]] = value
        return SimpleNamespace(modified_count=1)

    monkeypatch.setattr(service, "messages", SimpleNamespace(find_one=find_one))
    monkeypatch.setattr(router, "messages", SimpleNamespace(update_one=update_one))
    monkeypatch.setattr(
        service, "chatrooms", SimpleNamespace(find_one=AsyncMock(return_value=room))
    )
    monkeypatch.setattr(router, "get_owned_chatroom", AsyncMock(return_value=room))
    monkeypatch.setattr(
        service,
        "active_sources",
        AsyncMock(side_effect=lambda *_: [SOURCE] if state.active else []),
    )
    monkeypatch.setattr(
        service,
        "document_statuses",
        AsyncMock(
            side_effect=lambda *_: {
                SOURCE["document_id"]: "indexed" if state.active else "inactive"
            }
        ),
    )
    app = FastAPI()
    app.include_router(router.router, prefix="/api/v1")
    install_error_handlers(app)
    app.dependency_overrides[current_user] = lambda: user
    state.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    return state


@pytest.mark.parametrize("boundary", ["owner", "source", "revision", "race", "activity"])
async def test_state_writes_respect_ownership_scope_and_cas(
    setup: SimpleNamespace, boundary: str
) -> None:
    body = {"revision": 1, "activity_id": "call-activity", "state": {"period": "2024"}}
    message_id = str(setup.message["_id"])
    expected = 409
    if boundary == "owner":
        message_id = str(ObjectId())
        expected = 404
    if boundary == "source":
        setup.active = False
    if boundary == "revision":
        body["revision"] = 2
    if boundary == "race":
        setup.race = True
    if boundary == "activity":
        body["activity_id"] = "another-view"
        expected = 404
    async with setup.client as client:
        response = await client.patch(f"/api/v1/messages/{message_id}/visualization", json=body)
    assert response.status_code == expected
    assert setup.message["visualization"]["view"]["state"] == {}


async def test_snapshot_without_native_activities_is_unavailable(setup: SimpleNamespace) -> None:
    setup.message["visualization"] = {"title": "Invalid snapshot", "unknown": "Untrusted content"}
    async with setup.client as client:
        response = await client.get(f"/api/v1/messages/{setup.message['_id']}/visualization")
    assert response.status_code == 404


async def test_successful_state_write_is_scoped_to_one_activity(setup: SimpleNamespace) -> None:
    async with setup.client as client:
        response = await client.patch(
            f"/api/v1/messages/{setup.message['_id']}/visualization",
            json={"revision": 1, "activity_id": "call-activity", "state": {"period": "2024"}},
        )
    assert response.status_code == 200 and response.json()["revision"] == 2
    assert response.json()["view"]["state"] == {"call-activity": {"period": "2024"}}


async def test_retired_sources_have_no_executable_activity(setup: SimpleNamespace) -> None:
    setup.active = False
    async with setup.client as client:
        response = await client.get(f"/api/v1/messages/{setup.message['_id']}/visualization")
    assert response.status_code == 200 and response.json()["activities"] == []
    assert response.json()["read_only"] is True


async def test_followup_context_includes_only_the_selected_activity(setup: SimpleNamespace) -> None:
    setup.message["visualization"]["activities"].append({"id": "other-activity"})
    setup.message["visualization"]["view"]["state"] = {
        "call-activity": {"period": "2024"},
        "other-activity": {"mode": "all"},
    }
    result = await service.context(
        setup.room, setup.user, str(setup.message["_id"]), "call-activity"
    )
    assert [item["id"] for item in result["visualization"]["activities"]] == ["call-activity"]
    assert result["visualization"]["view"]["state"] == {"call-activity": {"period": "2024"}}
    with pytest.raises(ApiError) as missing:
        await service.context(setup.room, setup.user, str(setup.message["_id"]), "foreign")
    assert missing.value.status == 404


async def test_publication_rechecks_sources_and_keeps_prose(
    setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup.active = False
    monkeypatch.setattr(
        stream, "chatrooms", SimpleNamespace(find_one=AsyncMock(return_value=setup.room))
    )
    run = stream.AnswerRun(setup.room, setup.user, "Compare revenue", None)
    run.status = "completed"
    run.sources = [SOURCE]
    run.visualization = setup.message["visualization"]
    run.token("Revenue is 12 USD [1].")
    await run.check_visual()
    assert "visualization_error" in run.visual and run.visualization is None
    assert run.body_parts[0]["text"] == "Revenue is 12 USD [1]."
    assert [citation["n"] for citation in run.citations()] == [1]


async def test_an_answer_in_a_chat_deleted_meanwhile_is_saved_with_its_usage(
    setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    deleted = {**setup.room, "deleted_at": now(), "title": "Chat", "title_source": "user"}
    saved: list[dict] = []
    increments: list[dict] = []

    async def insert_one(document: dict) -> SimpleNamespace:
        saved.append(document)
        return SimpleNamespace(inserted_id=ObjectId())

    async def update_one(_: dict, update: dict) -> None:
        increments.append(update.get("$inc", {}))

    monkeypatch.setattr(stream, "messages", SimpleNamespace(insert_one=insert_one))
    monkeypatch.setattr(
        stream,
        "chatrooms",
        SimpleNamespace(find_one=AsyncMock(return_value=deleted), update_one=update_one),
    )
    run = stream.AnswerRun(deleted, setup.user, "Compare revenue", None)
    run.status = "completed"
    run.sources = [SOURCE]
    run.visualization = setup.message["visualization"]
    run.tracker.cost = 0.25
    run.token("Revenue is 12 USD [1].")
    await run.check_visual()
    await run.save(None)
    assert saved[0]["visualization"]["activities"] and saved[0]["usage"]["cost_usd"] == 0.25
    assert increments[0]["usage.cost_usd"] == 0.25


async def test_visual_index_lists_one_entry_per_family_and_pages_by_its_latest_version(
    setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = {}
    stamp = now()
    latest = {
        "_id": ObjectId(),
        "visualization": {"title": "Edited revenue"},
        "visualization_root_id": str(setup.message["_id"]),
        "created_at": stamp,
    }

    class Cursor:
        async def to_list(self) -> list[dict]:
            family = {"_id": latest["visualization_root_id"], "latest": latest, "versions": 3}
            return [family, {**family, "_id": "other"}]

    async def aggregate(pipeline: list) -> Cursor:
        recorded["pipeline"] = pipeline
        return Cursor()

    monkeypatch.setattr(
        router,
        "messages",
        SimpleNamespace(aggregate=aggregate, find_one=AsyncMock(return_value=latest)),
    )
    async with setup.client as client:
        response = await client.get(
            f"/api/v1/chatrooms/{setup.room['_id']}/visualizations?limit=1&before={latest['_id']}"
        )
    assert response.status_code == 200
    body = response.json()
    assert body["has_more"] is True
    assert body["items"] == [
        {
            "id": str(latest["_id"]),
            "root_id": latest["visualization_root_id"],
            "title": "Edited revenue",
            "created_at": iso(stamp),
            "versions": 3,
        }
    ]
    match, group, later = (recorded["pipeline"][i] for i in (0, 3, 4))
    assert match["$match"]["user_id"] == setup.user["_id"]
    assert match["$match"]["chatroom_id"] == setup.room["_id"]
    assert group["$group"]["_id"] == "$visualization_root_id"
    assert later["$match"]["$or"][1] == {
        "latest.created_at": stamp,
        "latest._id": {"$lt": latest["_id"]},
    }


async def test_versions_list_the_whole_family_of_a_view(
    setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = {}
    edit = {
        "_id": ObjectId(),
        "visualization": {"title": "Edited revenue"},
        "visualization_parent_id": str(setup.message["_id"]),
        "created_at": now(),
    }

    class Cursor:
        def sort(self, fields: list) -> "Cursor":
            return self

        def limit(self, count: int) -> "Cursor":
            recorded["limit"] = count
            return self

        async def to_list(self) -> list[dict]:
            return [edit, {**setup.message, "created_at": now()}]

    def find(query: dict, projection: dict) -> Cursor:
        recorded["query"] = query
        return Cursor()

    monkeypatch.setattr(router, "messages", SimpleNamespace(find=find))
    async with setup.client as client:
        response = await client.get(
            f"/api/v1/messages/{setup.message['_id']}/visualization/versions"
        )
        missing = await client.get(f"/api/v1/messages/{ObjectId()}/visualization/versions")
    assert response.status_code == 200 and missing.status_code == 404
    assert [item["id"] for item in response.json()["items"]] == [
        str(edit["_id"]),
        str(setup.message["_id"]),
    ]
    assert recorded["query"]["visualization_root_id"] == str(setup.message["_id"])
    assert recorded["query"]["user_id"] == setup.user["_id"]
    assert recorded["limit"] == router.MAX_VERSIONS + 1


@pytest.mark.parametrize("boundary", ["room", "cursor", "limit"])
async def test_visual_index_rejects_unowned_rooms_and_invalid_pagination(
    setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    if boundary == "room":
        router.get_owned_chatroom.side_effect = ApiError(404, "NOT_FOUND", "Not found.")
    monkeypatch.setattr(router, "messages", SimpleNamespace(find_one=AsyncMock(return_value=None)))
    suffix = (
        "?before=invalid" if boundary == "cursor" else "?limit=101" if boundary == "limit" else ""
    )
    async with setup.client as client:
        response = await client.get(f"/api/v1/chatrooms/{setup.room['_id']}/visualizations{suffix}")
    assert response.status_code == (422 if boundary == "limit" else 404)


def test_control_keys_with_nul_and_markup_of_only_whitespace_are_refused() -> None:
    with pytest.raises(ValidationError):
        ControlState(state={"bad\x00key": 1})
    with pytest.raises(ValidationError):
        UiCode(html="   \n ")


@pytest.mark.parametrize("edit", [False, True])
async def test_a_saved_answer_names_its_question_and_its_view_family(
    monkeypatch: pytest.MonkeyPatch, edit: bool
) -> None:
    room = {"_id": ObjectId(), "title_source": "user", "space_ids": ["finance"]}
    run = stream.AnswerRun(room, {"_id": ObjectId()}, "Show revenue", None)
    run.status, run.user_message_id = "completed", "question-id"
    # An edit carries its parent's family root; a new view has none until it is saved.
    run.visual = {
        "visualization": {"activities": []},
        "visualization_root_id": "root" if edit else None,
    }
    insert = AsyncMock()
    monkeypatch.setattr(stream, "messages", SimpleNamespace(insert_one=insert))
    monkeypatch.setattr(stream, "chatrooms", SimpleNamespace(update_one=AsyncMock()))
    message_id = await run.save(None)
    saved = insert.await_args.args[0]
    assert saved["user_message_id"] == "question-id"
    assert saved["visualization_root_id"] == ("root" if edit else message_id)
