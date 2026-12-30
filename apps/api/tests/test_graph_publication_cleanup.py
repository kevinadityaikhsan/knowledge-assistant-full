import json
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant.documents import service
from knowledge_assistant.knowledge import graph_store
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.spaces import evidence, facts, router


class Cursor:
    def __init__(self, records: list[dict]) -> None:
        self.records = records

    async def to_list(self) -> list[dict]:
        return self.records


class CleanupDocuments:
    def __init__(self, document: dict) -> None:
        self.document = document

    async def find_one_and_update(self, _: dict, update: dict, **__: object) -> dict:
        pending = self.document["cleanup_entities"]
        for entity_id in update["$addToSet"]["cleanup_entities"]["$each"]:
            if entity_id not in pending:
                pending.append(entity_id)
        return {**self.document, "cleanup_entities": list(pending)}

    async def update_one(self, _: dict, update: dict) -> None:
        for key in update.get("$unset", {}):
            self.document.pop(key, None)
        self.document |= update.get("$set", {})
        removed = update.get("$pull", {}).get("cleanup_entities", {}).get("$in", [])
        self.document["cleanup_entities"] = [
            entity_id for entity_id in self.document["cleanup_entities"] if entity_id not in removed
        ]


async def test_failed_publication_is_hidden_and_entity_names_use_only_active_mentions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active, failed = ObjectId(), ObjectId()
    stored = [
        {"_id": active, "space_id": "finance", "status": "indexed"},
        {"_id": failed, "space_id": "finance", "status": "failed"},
    ]

    def find(query: dict, _: dict) -> Cursor:
        return Cursor(
            [d for d in stored if all(d.get(key) == value for key, value in query.items())]
        )

    monkeypatch.setattr(evidence, "documents", SimpleNamespace(find=find))
    sources = [
        {
            "id": "f1",
            "document_id": str(active),
            "page": 1,
            "quotes": "[]",
            "constraints": "[]",
            "subject": {"id": "role", "name": "Unpublished name", "type": "group"},
            "object": None,
            "based_on": None,
        },
        {
            "id": "f2",
            "document_id": str(failed),
            "page": 1,
            "quotes": "[]",
            "constraints": "[]",
            "subject": {"id": "role", "name": "Unpublished name", "type": "group"},
            "object": None,
            "based_on": None,
        },
    ]

    async def graph_rows(query: str, **params: object) -> list[dict]:
        if query == evidence.ENTITY_METADATA:
            return [
                {
                    "id": "role",
                    "space_id": "finance",
                    "documents": [str(active)],
                    "mentions": [
                        {
                            "name": "Finance Manager",
                            "surface": "Finance Manager",
                            "type": "group",
                            "aliases": [],
                        }
                    ],
                }
            ]
        return [s for s in sources if s["document_id"] in params.get("published_ids", [])]

    monkeypatch.setattr(facts, "rows", graph_rows)
    monkeypatch.setattr(evidence, "kind_names", AsyncMock(return_value={}))
    monkeypatch.setattr(evidence, "rows", graph_rows)

    shown = await facts.list_facts("finance", None, None, None, None, 200)

    assert [fact["id"] for fact in shown] == ["f1"]
    assert shown[0]["subject"]["name"] == "Finance Manager"
    assert await facts.list_facts("finance", None, None, None, str(failed), 200) == []
    assert await evidence.published_ids("finance", "not-an-object-id") == []


async def test_entity_panel_rejects_an_entity_whose_only_document_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(router, "published_ids", AsyncMock(return_value=[]))
    with pytest.raises(ApiError) as error:
        await router.space_entity("finance", "unpublished", {"_id": ObjectId()}, None)
    assert error.value.status == 404


def test_an_entitys_documents_name_the_pages_or_worksheets_that_mention_it() -> None:
    mentions = [
        {"document_id": "p", "filename": "a.pdf", "page": 2, "worksheet": None},
        {"document_id": "x", "filename": "b.xlsx", "page": 3, "worksheet": "Notes"},
        {"document_id": "p", "filename": "a.pdf", "page": 4, "worksheet": None},
    ]
    assert [item["places"] for item in router._by_document(mentions)] == [
        [{"page": 2, "worksheet": None}, {"page": 4, "worksheet": None}],
        [{"page": 3, "worksheet": "Notes"}],
    ]


async def test_cleanup_retries_entity_repair_after_graph_links_are_deleted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = ObjectId()
    document: dict = {"_id": document_id, "cleanup_pending": True, "cleanup_entities": []}
    graph_has_links = True
    refreshed: list[list[str]] = []
    deleted: list[str] = []

    class Session:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def run(self, *_: object, **__: object) -> None:
            nonlocal graph_has_links
            assert document["cleanup_entities"] == ["shared"]
            graph_has_links = False

        async def execute_write(self, work: object) -> None:
            await work(self)

    async def touched(*_: object, **__: object) -> list[dict]:
        return [{"ids": ["shared"] if graph_has_links else []}]

    async def refresh(ids: list[str]) -> None:
        refreshed.append(list(ids))
        if len(refreshed) == 1:
            raise RuntimeError("embedding unavailable")

    async def delete_artifacts(value: str) -> None:
        deleted.append(value)

    collection = CleanupDocuments(document)
    removed_conflicts = AsyncMock()
    monkeypatch.setattr(graph_store, "driver", SimpleNamespace(session=Session))
    monkeypatch.setattr(graph_store, "rows", touched)
    monkeypatch.setattr(graph_store, "documents", collection)
    monkeypatch.setattr(graph_store, "refresh_entities", refresh)
    monkeypatch.setattr(service, "documents", collection)
    monkeypatch.setattr(service, "conflicts", SimpleNamespace(delete_many=removed_conflicts))
    monkeypatch.setattr(service.storage, "delete_artifacts", delete_artifacts)

    with pytest.raises(RuntimeError, match="embedding unavailable"):
        await service.clean_up(document_id)
    assert not graph_has_links
    assert document["cleanup_pending"]
    assert document["cleanup_entities"] == ["shared"]
    assert deleted == []

    await service.clean_up(document_id)

    assert refreshed == [["shared"], ["shared"]]
    assert deleted == [str(document_id)]
    assert "cleanup_pending" not in document
    assert document["cleanup_entities"] == []
    removed_conflicts.assert_awaited_once_with({"document_ids": str(document_id)})


async def test_a_fact_is_written_with_its_quotes_and_titles() -> None:
    written: list[dict] = []

    class Transaction:
        async def run(self, query: str, **params: object) -> None:
            written.append(params)

    quotes = [{"text": "600 mg", "before": "Linezolid", "after": ""}]
    fact = {"id": "f", "quotes": quotes, "constraints": [], "titles": ["CRRT"]}
    knowledge = {"entities": [], "mentions": [], "facts": [fact]}
    await graph_store._write_knowledge(
        Transaction(), {"_id": "d", "space_id": "s"}, knowledge, True
    )
    [stored] = written[2]["facts"]
    assert json.loads(stored["quotes"]) == quotes and stored["titles"] == ["CRRT"]


async def test_a_fact_is_shown_with_its_quotes_as_written_each_saying_if_it_is_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(evidence, "entity_metadata", AsyncMock(return_value={}))
    quotes = [
        {"text": "COPD", "before": "", "after": "36%", "unconfirmed": False},
        {"text": "36%", "before": "COPD", "after": "", "unconfirmed": True},
    ]
    found = [{"id": "f", "document_id": "d", "page": 6, "quotes": json.dumps(quotes)}]
    ends = {"subject": None, "object": None, "based_on": None, "constraints": "[]"}
    shown = await evidence.public_facts([found[0] | ends], ["d"])
    assert [fact["quotes"] for fact in shown] == [quotes]


@pytest.mark.parametrize(("conflicts", "repaired"), [(2, True), (3, False)])
async def test_a_refresh_that_meets_a_concurrent_write_reads_again_within_its_bound(
    monkeypatch: pytest.MonkeyPatch, conflicts: int, repaired: bool
) -> None:
    calls: list[int] = []

    async def refresh(_: list[str]) -> None:
        calls.append(1)
        if len(calls) <= conflicts:
            raise graph_store.StaleMentions("Entity mentions changed during metadata refresh.")

    pulled = AsyncMock()
    monkeypatch.setattr(graph_store, "refresh_entities", refresh)
    monkeypatch.setattr(graph_store, "documents", SimpleNamespace(update_one=pulled))
    if repaired:
        await graph_store.repair_entities(str(ObjectId()), ["e"])
    else:
        # Past its bound the conflict stays loud, and the marker stays for maintenance.
        with pytest.raises(graph_store.StaleMentions):
            await graph_store.repair_entities(str(ObjectId()), ["e"])
    assert len(calls) == min(conflicts + 1, graph_store.REFRESH_TRIES)
    assert pulled.await_count == int(repaired)
