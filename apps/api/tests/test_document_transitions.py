import copy
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from fastapi import UploadFile
from pymongo.errors import DuplicateKeyError

from knowledge_assistant.documents import router, service
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.worker import handle_failure


async def test_two_auto_approved_uploads_cannot_take_the_same_version_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = []
    collision = DuplicateKeyError(
        "version slot occupied", details={"keyPattern": {"space_id": 1, "filename_key": 1}}
    )

    async def insert(document: dict) -> None:
        stored.append(copy.deepcopy(document))

    async def publish(query: dict, update: dict, **_: object) -> dict:
        record = next(d for d in stored if d["_id"] == query["_id"])
        if update["$set"]["status"] == "queued" and any(d["status"] == "queued" for d in stored):
            raise collision
        record.update(update["$set"])
        record.pop("upload_started_at", None)
        return copy.deepcopy(record)

    async def view(document: dict, _: dict) -> dict:
        return document

    monkeypatch.setattr(router, "current_versions", AsyncMock(return_value=[]))
    monkeypatch.setattr(router, "indexing_version", AsyncMock(return_value=False))
    monkeypatch.setattr(router, "page_count", lambda _: 1)
    monkeypatch.setattr(router, "refuse_copy", AsyncMock())
    monkeypatch.setattr(router, "documents", SimpleNamespace(insert_one=insert))
    monkeypatch.setattr(service, "documents", SimpleNamespace(find_one_and_update=publish))
    monkeypatch.setattr(router, "document_view", view)
    monkeypatch.setattr(router.storage, "put_file", AsyncMock())
    monkeypatch.setattr(router, "require_space", AsyncMock())
    admin = {"_id": ObjectId(), "role": "admin", "name": "Admin"}
    for _ in range(2):
        await router.upload(
            admin, UploadFile(filename="Policy.pdf", file=io.BytesIO(b"%PDF fixture")), "finance"
        )
    assert [document["status"] for document in stored] == ["queued", "pending_review"]
    assert stored[1]["reviewed_at"] is None
    assert stored[1]["processing"]["queued_at"] is None


async def test_approval_of_another_inflight_version_keeps_it_in_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = {"_id": ObjectId(), "status": "pending_review"}
    write = AsyncMock(
        side_effect=DuplicateKeyError(
            "version slot occupied", details={"keyPattern": {"space_id": 1, "filename_key": 1}}
        )
    )
    monkeypatch.setattr(service, "documents", SimpleNamespace(find_one_and_update=write))
    with pytest.raises(ApiError) as error:
        await service.change_status(document, ("pending_review",), "queued", service.WORKER)
    assert error.value.code == "DOCUMENT_VERSION_IN_PROGRESS"
    assert document["status"] == "pending_review"


async def test_replacement_confirmation_is_bound_to_the_versions_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current = {
        "_id": ObjectId(),
        "filename": "Policy.pdf",
        "status": "indexed",
        "uploaded_by": service.WORKER,
        "processing": {"finished_at": None},
    }
    pending = {
        "_id": ObjectId(),
        "filename_key": "policy",
        "space_id": "finance",
        "status": "pending_review",
    }
    monkeypatch.setattr(router, "get_document", AsyncMock(return_value=pending))
    monkeypatch.setattr(router, "current_versions", AsyncMock(return_value=[current]))
    transition = AsyncMock(return_value=pending)
    monkeypatch.setattr(router, "change_status", transition)
    monkeypatch.setattr(router, "document_view", AsyncMock(return_value={}))
    admin = {"_id": ObjectId(), "name": "Admin"}
    for ids in ([], [str(ObjectId())]):
        with pytest.raises(ApiError) as error:
            await router.approve(
                str(pending["_id"]),
                router.ApproveBody(replace_confirmed=True, replacement_ids=ids),
                admin,
            )
        assert error.value.code == "REPLACE_CONFIRMATION_REQUIRED"
    transition.assert_not_awaited()
    await router.approve(
        str(pending["_id"]),
        router.ApproveBody(replace_confirmed=True, replacement_ids=[str(current["_id"])]),
        admin,
    )
    assert transition.await_args.kwargs["extra"]["replacement_ids"] == [current["_id"]]


async def test_an_upload_names_the_document_it_replaces_and_waits_for_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current = {"_id": ObjectId(), "space_id": "finance", "status": "indexed", "filename": "A.pdf"}
    stored: list[dict] = []
    asked = AsyncMock(return_value=[current])
    monkeypatch.setattr(service, "get_document", AsyncMock(return_value=current))
    monkeypatch.setattr(router, "current_versions", asked)
    monkeypatch.setattr(router, "page_count", lambda _: 1)
    monkeypatch.setattr(router, "refuse_copy", AsyncMock())
    monkeypatch.setattr(
        router, "documents", SimpleNamespace(insert_one=AsyncMock(side_effect=stored.append))
    )
    monkeypatch.setattr(router, "finish_upload", AsyncMock(side_effect=lambda document: document))
    monkeypatch.setattr(
        router, "document_view", AsyncMock(side_effect=lambda document, _: document)
    )
    monkeypatch.setattr(router.storage, "put_file", AsyncMock())
    monkeypatch.setattr(router, "require_space", AsyncMock())
    admin = {"_id": ObjectId(), "role": "admin", "name": "Admin"}

    async def upload(space: str) -> dict:
        file = UploadFile(filename="Second edition.pdf", file=io.BytesIO(b"%PDF fixture"))
        return await router.upload(admin, file, space, str(current["_id"]))

    uploaded = await upload("finance")
    assert uploaded["status"] == "pending_review"
    assert uploaded["replaces"] == asked.await_args.args[0]["replaces"] == current["_id"]
    with pytest.raises(ApiError) as other_space:
        await upload("school")
    current["status"] = "processing"
    with pytest.raises(ApiError) as unfinished:
        await upload("finance")
    assert (other_space.value.status, unfinished.value.code) == (404, "INVALID_STATE")
    assert len(stored) == 1


async def test_a_new_predecessor_requires_review_before_any_indexing_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from knowledge_assistant.indexing import pipeline

    previous = {
        "_id": ObjectId(),
        "filename": "Policy.pdf",
        "status": "indexed",
        "uploaded_by": service.WORKER,
        "processing": {"finished_at": None},
    }
    document = {
        "_id": ObjectId(),
        "filename_key": "policy",
        "space_id": "finance",
        "status": "processing",
        "processing": {"round": 0, "attempts": 1},
        "replacement_ids": [],
    }
    monkeypatch.setattr(service, "current_versions", AsyncMock(return_value=[previous]))
    read_pdf = AsyncMock()
    monkeypatch.setattr(pipeline.storage, "get_file", read_pdf)
    with pytest.raises(ApiError) as error:
        await pipeline.index_document(document)
    assert error.value.code == "REPLACE_CONFIRMATION_REQUIRED"
    read_pdf.assert_not_awaited()
    transition = AsyncMock()
    monkeypatch.setattr("knowledge_assistant.worker.change_status", transition)
    await handle_failure(document, error.value)
    assert transition.await_args.args[2] == "pending_review"
    restarted = transition.await_args.kwargs["extra"]
    # The review starts a new round, and the runs of the earlier one stay recorded.
    assert restarted["processing.attempts"] == 0 and restarted["processing.round"] == 1
    assert "processing.stages" not in restarted
    document["replacement_ids"] = [previous["_id"]]
    assert await service.confirmed_versions(document) == [previous]


async def test_a_retry_is_a_new_round_whose_attempts_count_afresh_and_keeps_earlier_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transition = AsyncMock()
    failed = {"_id": ObjectId(), "processing": {"round": 2, "attempts": 3}}
    monkeypatch.setattr(router, "get_document", AsyncMock(return_value=failed))
    monkeypatch.setattr(router, "change_status", transition)
    monkeypatch.setattr(router, "document_view", AsyncMock())
    await router.retry("id", {"_id": ObjectId(), "name": "Admin"})
    restarted = transition.await_args.kwargs["extra"]
    assert restarted["processing.attempts"] == 0 and restarted["processing.round"] == 3
    assert "processing.stages" not in restarted
    assert restarted["processing.stopped"] is False


async def test_failed_status_write_does_not_touch_graph_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = {"_id": ObjectId(), "status": "indexed"}
    monkeypatch.setattr(router, "get_document", AsyncMock(return_value=document))
    monkeypatch.setattr(router, "change_status", AsyncMock(side_effect=RuntimeError("Mongo down")))
    sync = AsyncMock()
    monkeypatch.setattr(router, "sync_search_state", sync)
    with pytest.raises(RuntimeError, match="Mongo down"):
        await router._set_active(str(document["_id"]), {"_id": ObjectId(), "name": "Admin"}, False)
    sync.assert_not_awaited()


async def test_failed_graph_sync_reports_pending_and_the_retry_uses_the_latest_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = {"_id": ObjectId(), "status": "indexed", "search_revision": 0}
    updated = {**document, "status": "inactive", "search_revision": 1, "search_sync_pending": True}
    monkeypatch.setattr(router, "get_document", AsyncMock(return_value=document))
    transition = AsyncMock(return_value=updated)
    monkeypatch.setattr(router, "change_status", transition)
    monkeypatch.setattr(
        router, "sync_search_state", AsyncMock(side_effect=RuntimeError("Neo down"))
    )
    with pytest.raises(ApiError) as error:
        await router._set_active(str(document["_id"]), {"_id": ObjectId(), "name": "Admin"}, False)
    assert (error.value.status, error.value.code) == (503, "SEARCH_SYNC_PENDING")
    assert transition.await_args.kwargs["increments"] == {"search_revision": 1}
    assert transition.await_args.kwargs["extra"] == {"search_sync_pending": True}

    latest = {**updated, "status": "indexed", "search_revision": 2}
    monkeypatch.setattr(service, "get_document", AsyncMock(return_value=latest))
    graph = AsyncMock()
    write = AsyncMock()
    monkeypatch.setattr(service, "set_searchable", graph)
    monkeypatch.setattr(service, "documents", SimpleNamespace(update_one=write))
    await service.sync_search_state(document["_id"])
    graph.assert_awaited_once_with(str(document["_id"]), True, 2)
    assert write.await_args.args[0] == {
        "_id": document["_id"],
        "status": "indexed",
        "search_revision": 2,
    }
