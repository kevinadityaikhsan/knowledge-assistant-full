import asyncio
import copy
import io
from collections.abc import AsyncIterator
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from fastapi import UploadFile
from pymongo.errors import AutoReconnect, WriteError

from knowledge_assistant.clients import storage
from knowledge_assistant.documents import router, service
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now


class UploadRecords:
    def __init__(self) -> None:
        self.record: dict = {}
        self.copy: dict | None = None

    async def find_one(self, _: dict) -> dict | None:
        return self.copy

    async def insert_one(self, document: dict) -> None:
        self.record = copy.deepcopy(document)

    async def find_one_and_update(self, query: dict, update: dict, **_: object) -> dict | None:
        if self.record["status"] != query["status"]:
            return None
        self.record.update(update["$set"])
        self.record.pop("upload_started_at", None)
        return copy.deepcopy(self.record)

    async def update_many(self, query: dict, update: dict) -> None:
        if (
            self.record["status"] == "uploading"
            and self.record["upload_started_at"] < query["upload_started_at"]["$lt"]
        ):
            self.record.update(update["$set"])

    def find(self, query: dict, _: dict) -> AsyncIterator[dict]:
        async def rows() -> AsyncIterator[dict]:
            if self.record["status"] in query["status"]["$in"]:
                yield self.record

        return rows()


@pytest.fixture
def upload_records(monkeypatch: pytest.MonkeyPatch) -> UploadRecords:
    monkeypatch.setattr(router, "require_space", AsyncMock())
    records = UploadRecords()
    monkeypatch.setattr(router, "documents", records)
    monkeypatch.setattr(service, "documents", records)
    monkeypatch.setattr(router, "current_versions", AsyncMock(return_value=[]))
    monkeypatch.setattr(router, "indexing_version", AsyncMock(return_value=False))
    monkeypatch.setattr(router, "page_count", lambda _: 1)
    monkeypatch.setattr(router, "document_view", AsyncMock(return_value={}))
    monkeypatch.setattr(storage, "put_file", AsyncMock())
    monkeypatch.setattr(storage, "delete_artifacts", AsyncMock())

    async def candidates(cutoff: object) -> AsyncIterator[list[str]]:
        assert abs((now() - cutoff).total_seconds() - 3600) < 5
        yield [str(records.record["_id"])]

    monkeypatch.setattr(storage, "artifact_ids_before", candidates)
    return records


async def submit() -> dict:
    return await router.upload(
        {"_id": ObjectId(), "role": "admin", "name": "Admin"},
        UploadFile(filename="A.pdf", file=io.BytesIO(b"%PDF fixture")),
        "finance",
    )


async def test_the_same_file_under_another_name_is_refused_before_it_is_stored(
    upload_records: UploadRecords,
) -> None:
    upload_records.copy = {"filename": "Policy.pdf", "status": "indexed"}
    with pytest.raises(ApiError, match='already in this space as "Policy.pdf"'):
        await submit()
    storage.put_file.assert_not_awaited()


async def test_another_users_unpublished_copy_is_not_named(upload_records: UploadRecords) -> None:
    upload_records.copy = {
        "filename": "Policy.pdf",
        "status": "pending_review",
        "uploaded_by": {"user_id": ObjectId()},
    }
    with pytest.raises(ApiError) as refused:
        await service.refuse_copy("finance", "hash", {"_id": ObjectId(), "role": "user"})
    assert refused.value.message == "This file is already in this space."


async def test_storage_requires_an_acknowledged_reservation(
    upload_records: UploadRecords,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(upload_records, "insert_one", AsyncMock(side_effect=WriteError("Rejected")))
    with pytest.raises(WriteError):
        await submit()
    storage.put_file.assert_not_awaited()


@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize("cancelled", [False, True])
async def test_uncertain_publication_retains_only_committed_sources(
    upload_records: UploadRecords,
    monkeypatch: pytest.MonkeyPatch,
    committed: bool,
    cancelled: bool,
) -> None:
    original = upload_records.find_one_and_update

    async def publish(query: dict, update: dict, **options: object) -> None:
        if committed:
            await original(query, update, **options)
        raise asyncio.CancelledError() if cancelled else AutoReconnect("Acknowledgement lost")

    monkeypatch.setattr(upload_records, "find_one_and_update", publish)
    with pytest.raises(asyncio.CancelledError if cancelled else AutoReconnect):
        await submit()
    if not committed:
        assert not service.can_see({"role": "admin"}, upload_records.record)
        upload_records.record["upload_started_at"] = now() - timedelta(hours=2)
    await service.clean_orphaned_uploads()
    assert storage.delete_artifacts.await_count == (0 if committed else 1)
    assert upload_records.record["status"] == ("queued" if committed else "deleted")


async def test_expired_reservation_fences_a_late_publication(
    upload_records: UploadRecords,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered, release = asyncio.Event(), asyncio.Event()
    original = upload_records.find_one_and_update

    async def publish(query: dict, update: dict, **options: object) -> dict | None:
        entered.set()
        await release.wait()
        return await original(query, update, **options)

    monkeypatch.setattr(upload_records, "find_one_and_update", publish)
    task = asyncio.create_task(submit())
    await entered.wait()
    upload_records.record["upload_started_at"] = now() - timedelta(hours=2)
    await service.clean_orphaned_uploads()
    release.set()
    with pytest.raises(ApiError) as error:
        await task
    assert error.value.code == "INVALID_STATE"
    assert upload_records.record["status"] == "deleted"
    storage.delete_artifacts.assert_awaited_once()


async def test_late_storage_write_remains_discoverable_after_expiry(
    upload_records: UploadRecords,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered, release = asyncio.Event(), asyncio.Event()

    async def put(*_: object) -> None:
        entered.set()
        await release.wait()

    monkeypatch.setattr(storage, "put_file", put)
    task = asyncio.create_task(submit())
    await entered.wait()
    upload_records.record["upload_started_at"] = now() - timedelta(hours=2)
    await service.clean_orphaned_uploads()
    release.set()
    with pytest.raises(ApiError):
        await task
    await service.clean_orphaned_uploads()
    assert storage.delete_artifacts.await_count == 2
    assert upload_records.record["cleanup_pending"]


async def test_storage_scan_limits_candidates_to_old_document_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old, recent = str(ObjectId()), str(ObjectId())
    cutoff = now() - timedelta(hours=1)
    pages = [
        {
            "Contents": [
                {"Key": f"documents/{old}.pdf", "LastModified": cutoff - timedelta(seconds=1)},
                {"Key": f"documents/{old}.source", "LastModified": cutoff - timedelta(seconds=1)},
                {"Key": f"documents/{recent}.pdf", "LastModified": now()},
                {"Key": "documents/notes.pdf", "LastModified": cutoff - timedelta(days=1)},
                {"Key": f"mlflow/{old}.pdf", "LastModified": cutoff - timedelta(days=1)},
            ]
        },
        {},
    ]

    def paginate(**options: object) -> list[dict]:
        assert options["Prefix"] == "documents/" and options["PaginationConfig"] == {
            "PageSize": 1000
        }
        return pages

    monkeypatch.setattr(
        storage, "s3", SimpleNamespace(get_paginator=lambda _: SimpleNamespace(paginate=paginate))
    )
    assert [ids async for ids in storage.artifact_ids_before(cutoff)] == [[old]]


async def test_a_spreadsheet_stores_only_its_original_and_counts_its_worksheets(
    upload_records: UploadRecords,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(router, "to_pdf", AsyncMock(side_effect=AssertionError))
    stored = []

    async def put(document_id: str, kind: str, data: bytes) -> None:
        stored.append(kind)
        raise RuntimeError("S3 unavailable")

    monkeypatch.setattr(storage, "put_file", put)
    with pytest.raises(RuntimeError, match="S3 unavailable"):
        await router.upload(
            {"_id": ObjectId(), "role": "admin", "name": "Admin"},
            UploadFile(filename="Values.csv", file=io.BytesIO(b"A,B\n1,2\n,3\n")),
            "finance",
        )
    assert stored == ["source"]
    record = upload_records.record
    assert record["page_count"] == 1 and "original_available" not in record
    # A write that fails leaves the upload unpublished until the cleanup removes it.
    assert record["status"] == "uploading"
    record["upload_started_at"] = now() - timedelta(hours=2)
    await service.clean_orphaned_uploads()
    storage.delete_artifacts.assert_awaited_once()


async def test_deleting_artifacts_propagates_a_partial_storage_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted = []

    def delete_object(**kwargs: object) -> None:
        deleted.append(kwargs["Key"])
        if str(kwargs["Key"]).endswith(".source"):
            raise RuntimeError("Source removal failed")

    monkeypatch.setattr(storage, "s3", SimpleNamespace(delete_object=delete_object))
    with pytest.raises(RuntimeError, match="Source removal failed"):
        await storage.delete_artifacts("a" * 24)
    assert deleted == [f"documents/{'a' * 24}.{kind}" for kind in ("pdf", "html", "source")]


async def test_a_received_file_is_held_as_received_and_a_made_pdf_names_its_conversion(
    monkeypatch: pytest.MonkeyPatch, upload_records: UploadRecords, lineage_records: dict
) -> None:
    await submit()
    # A PDF upload is its own PDF, held once.
    assert [call.args[1] for call in storage.put_file.await_args_list] == ["pdf"]
    storage.put_file.reset_mock()
    monkeypatch.setattr(router, "check_format", lambda *_: "docx")
    monkeypatch.setattr(router, "to_pdf", AsyncMock(return_value=b"%PDF made"))
    await router.upload(
        {"_id": ObjectId(), "role": "admin", "name": "Admin"},
        UploadFile(filename="B.docx", file=io.BytesIO(b"word bytes")),
        "finance",
    )
    stored = {call.args[1]: call.args[2] for call in storage.put_file.await_args_list}
    assert stored == {"source": b"word bytes", "pdf": b"%PDF made"}
    [run] = lineage_records["activities"].rows.values()
    assert (run["name"], run["agents"]) == ("convert", ["gotenberg"])
    assert upload_records.record["pdf_activity"] == run["_id"]
