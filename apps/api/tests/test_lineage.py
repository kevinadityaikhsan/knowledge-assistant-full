"""Every derived item points to the activity that made it, which names its code and models."""

import asyncio
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant import lineage
from knowledge_assistant.indexing import pipeline
from knowledge_assistant.knowledge import graph_store
from knowledge_assistant.usage.tracker import UsageTracker


def test_the_code_version_is_a_digest_of_the_package_source() -> None:
    assert len(lineage.CODE_VERSION) == 16 and int(lineage.CODE_VERSION, 16) >= 0
    assert lineage._code_version() == lineage.CODE_VERSION


async def test_a_write_outside_any_activity_is_refused_and_one_inside_names_it() -> None:
    with pytest.raises(RuntimeError, match="outside any activity"):
        lineage.activity()
    with lineage.acting("run-1"):
        assert lineage.activity() == "run-1"
        # A task the activity starts writes for it too.
        assert await asyncio.create_task(_named()) == "run-1"
    with pytest.raises(RuntimeError):
        lineage.activity()


async def _named() -> str:
    await asyncio.sleep(0)
    return lineage.activity()


async def test_two_stages_running_together_each_write_for_their_own_activity() -> None:
    async def one(name: str) -> str:
        with lineage.acting(name):
            await asyncio.sleep(0)
            return lineage.activity()

    assert await asyncio.gather(one("embed"), one("split")) == ["embed", "split"]


async def test_a_stage_record_is_the_activity_its_writes_point_to(
    monkeypatch, lineage_records: dict
) -> None:
    update = AsyncMock()
    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=update))
    document = {"_id": ObjectId(), "processing": {"round": 0, "attempts": 2}}

    async def work(tracker: UsageTracker, _: pipeline.Progress) -> str:
        tracker.models.add("gpt-6-luna")
        return lineage.activity()

    written = await pipeline.run_stage(document, "extract", None, work, shown=False)
    [stage] = lineage_records["activities"].rows.values()
    assert stage["_id"] == written and stage["code"] == lineage.CODE_VERSION
    assert (stage["name"], stage["attempt"], stage["agents"]) == ("extract", 2, ["gpt-6-luna"])


async def test_each_graph_write_carries_the_activity_that_made_it(monkeypatch) -> None:
    rows = AsyncMock()
    monkeypatch.setattr(graph_store, "rows", rows)
    document = {"_id": ObjectId(), "space_id": "s", "filename": "a.pdf"}
    chunk = {"id": "c", "embedding": [1.0], "statements": "[]", "statements_answer": "k"}
    chunk |= {"extraction_answer": "e"}
    with lineage.acting("run-7"):
        await graph_store.store_chunks(document, [chunk])
        await graph_store.store_embeddings([chunk])
        await graph_store.keep_statements([chunk])
        await graph_store.keep_extractions([chunk])
    assert [call.kwargs["activity"] for call in rows.await_args_list] == ["run-7"] * 4
    with pytest.raises(RuntimeError):
        await graph_store.keep_statements([chunk])


async def test_the_indexing_record_shows_the_finished_runs_of_the_current_round(
    lineage_records: dict,
) -> None:
    from knowledge_assistant.documents import service

    held = lineage_records["activities"]
    for run, round_, finished in (("a", 0, True), ("b", 1, True), ("c", 1, False)):
        row = {"_id": run, "subject": {"document": "d"}, "round": round_, "started_at": run}
        await held.insert_one(row | ({"duration_ms": 5} if finished else {}))
    document = {"_id": "d", "processing": {"round": 1}}
    # A retry's new round leaves the earlier runs recorded, and a running one isn't shown yet.
    assert [run["_id"] for run in await service.current_runs(document)] == ["b"]
    assert set(held.rows) == {"a", "b", "c"}


async def test_a_retired_document_takes_its_runs_and_decisions_with_it(
    monkeypatch, lineage_records: dict
) -> None:
    from knowledge_assistant.documents import service

    for name in ("remove_document",):
        monkeypatch.setattr(service, name, AsyncMock())
    monkeypatch.setattr(service.storage, "delete_artifacts", AsyncMock())
    monkeypatch.setattr(service, "conflicts", SimpleNamespace(delete_many=AsyncMock()))
    monkeypatch.setattr(service, "documents", SimpleNamespace(update_one=AsyncMock()))
    gone, kept = ObjectId(), ObjectId()
    runs, made = lineage_records["activities"], lineage_records["decisions"]
    await runs.insert_many(
        [
            {"_id": "r1", "subject": {"document": str(gone)}},
            {"_id": "r2", "subject": {"space": "s"}},
        ]
    )
    about = {"subject": {"pair": "p", "documents": [str(gone), str(kept)]}, "activity": "r2"}
    await made.insert_many(
        [
            {"_id": 1, "activity": "r1", "subject": {}},
            about | {"_id": 2},
            {"_id": 3, "activity": "r2", "subject": {}},
        ]
    )
    held = lineage_records["answers"]
    await held.insert_many(
        [
            {"_id": "own", "activities": ["r1"]},
            {"_id": "shared", "activities": ["r1", "r2"]},
        ]
    )
    await service.clean_up(gone)
    assert set(runs.rows) == {"r2"} and set(made.rows) == {3}
    # An answer another run still rests on stays, named only by that run.
    assert held.rows == {"shared": {"_id": "shared", "activities": ["r2"]}}


async def test_a_space_sweep_is_a_run_of_its_own(monkeypatch, lineage_records: dict) -> None:
    from knowledge_assistant.indexing import conflicts

    async def find(space_id: str, document_id: None, tracker: UsageTracker, **_: object) -> int:
        tracker.cost += 0.02
        assert lineage.activity()
        return 2

    monkeypatch.setattr(conflicts, "find_conflicts", find)
    from conftest import Records

    held = Records()
    held.rows = {"c1": {"_id": "c1", "space_id": "finance", "activity": "named"}}
    monkeypatch.setattr(conflicts, "conflicts", held)
    monkeypatch.setattr(conflicts, "activities", lineage_records["activities"])
    earlier = [
        ("named", "finance"),
        ("unnamed", "finance"),
        ("elsewhere", "hr"),
        ("entities", "finance"),
    ]
    for run, space in earlier:
        name = "entities" if run == "entities" else "conflicts"
        lineage_records["activities"].rows[run] = {
            "_id": run,
            "subject": {"space": space},
            "name": name,
        }
    assert await conflicts.swept("finance", replace_open=True) == (2, 0.02)
    # An earlier sweep no conflict names goes, while a named one, another space's or step's stays.
    assert {"named", "elsewhere", "entities"} <= set(lineage_records["activities"].rows)
    assert "unnamed" not in lineage_records["activities"].rows
    for run, _ in earlier:
        lineage_records["activities"].rows.pop(run, None)
    [run] = lineage_records["activities"].rows.values()
    assert (run["subject"], run["name"], run["cost_usd"]) == (
        {"space": "finance"},
        "conflicts",
        0.02,
    )


async def test_a_kept_answer_is_reused_by_the_newest_one_its_checks_accept(
    lineage_records: dict,
) -> None:
    def accept(answer: str) -> str:
        if answer == "stale":
            raise ValueError("refused by today's checks")
        return answer.upper()

    with lineage.acting("run-1"):
        first = await lineage.answered("req", "split", "luna", "asked", ["wrong", "fine"])
    kept = lineage_records["answers"].rows[first]
    assert (kept["answer"], kept["tries"], kept["activities"]) == (
        "fine",
        ["wrong", "fine"],
        ["run-1"],
    )
    with lineage.acting("run-2"):
        await lineage.answered("req", "split", "luna", "asked", ["stale"])
        assert await lineage.reused("req", accept) == ("FINE", first)
        assert await lineage.reused("other", accept) is None
    # The run that reused the answer is named on it, and the refused one stays as it was.
    assert kept["activities"] == ["run-1", "run-2"]


async def test_a_run_names_the_embedding_model_beside_the_models_its_tracker_saw(
    monkeypatch, lineage_records: dict
) -> None:
    monkeypatch.setattr(
        lineage, "embed_documents", AsyncMock(return_value=([[1.0]], "embeddinggemma@abc"))
    )
    tracker = UsageTracker()
    tracker.models.add("gpt-6-luna")
    async with lineage.recorded({"document": "d"}, "embed") as ended:
        assert await lineage.embedded(["Rule."]) == [[1.0]]
        ended |= lineage.tracked(tracker)
    [run] = lineage_records["activities"].rows.values()
    assert run["agents"] == ["embeddinggemma@abc", "gpt-6-luna"]
    # A vector made outside any run would be stored with no line to its maker, so it is refused.
    with pytest.raises(RuntimeError, match="outside any activity"):
        await lineage.embedded(["Rule."])


async def test_a_cancelled_step_is_recorded_as_unfinished(lineage_records: dict) -> None:
    async def step() -> None:
        async with lineage.recorded({"document": "d"}, "extract"):
            await asyncio.sleep(10)

    task = asyncio.create_task(step())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    [run] = lineage_records["activities"].rows.values()
    assert run["error"].startswith("CancelledError") and "duration_ms" in run


async def test_a_deleted_space_takes_its_conflict_checks_with_it(
    monkeypatch, lineage_records: dict
) -> None:
    from knowledge_assistant.spaces import router

    monkeypatch.setattr(
        router, "documents", SimpleNamespace(count_documents=AsyncMock(return_value=0))
    )
    monkeypatch.setattr(
        router, "chatrooms", SimpleNamespace(count_documents=AsyncMock(return_value=0))
    )
    monkeypatch.setattr(router, "remove_entry", AsyncMock())
    runs = lineage_records["activities"]
    await runs.insert_many(
        [{"_id": "s1", "subject": {"space": "hse"}}, {"_id": "s2", "subject": {"space": "hr"}}]
    )
    await lineage_records["answers"].insert_one({"_id": "a", "activities": ["s1"]})
    await router.delete_space("hse", SimpleNamespace())
    assert set(runs.rows) == {"s2"} and not lineage_records["answers"].rows


async def test_a_run_names_the_model_behind_each_alias_it_asked_never_the_alias() -> None:
    from uuid import uuid4

    from knowledge_assistant.aliases import ALIASES

    tracker = UsageTracker()
    await tracker.on_chat_model_start({}, [], run_id=uuid4(), metadata={"ls_model_name": "ocr"})
    used = {"purpose": "decide_indexing", "input_tokens": 1, "output_tokens": 1}
    await tracker.on_custom_event("system_one_usage", used, run_id=uuid4())
    expected = {ALIASES["ocr"].model, ALIASES["decide_indexing"].model}
    assert lineage.tracked(tracker)["agents"] == sorted(expected)


async def test_a_run_that_embeds_nothing_names_no_embedding_model(lineage_records: dict) -> None:
    async with lineage.recorded({"document": "d"}, "write"):
        assert await lineage.embedded([]) == []
    [run] = lineage_records["activities"].rows.values()
    assert "vectors" not in run and not run.get("agents")


async def test_a_run_that_reuses_an_answer_names_its_model_as_one_that_asked_afresh(
    lineage_records: dict,
) -> None:
    async with lineage.recorded({"document": "d"}, "extract", round=0):
        await lineage.answered("req", "extract", "gpt-6-luna", "asked", ["fine"])
    async with lineage.recorded({"document": "d"}, "extract", round=1):
        assert await lineage.reused("req", str) == ("fine", ANY)
    runs = sorted(lineage_records["activities"].rows.values(), key=lambda run: run["round"])
    # The retry asked no model, yet what it made rests on the model's answer, so it names it.
    assert runs[1]["agents"] == ["gpt-6-luna"]


@pytest.mark.parametrize(("stored", "served"), [("gemma@1", True), ("gemma@0", False)])
async def test_a_query_is_compared_only_with_vectors_of_its_own_model(
    monkeypatch, lineage_records: dict, stored: str, served: bool
) -> None:
    from conftest import Records

    held = Records()
    held.rows = {
        "d1": {"_id": "d1", "space_id": "s", "status": "indexed"},
        "d2": {"_id": "d2", "space_id": "s", "status": "failed"},
    }
    monkeypatch.setattr(lineage, "documents", held)
    monkeypatch.setattr(lineage, "embed_query", AsyncMock(return_value=([0.5], "gemma@1")))
    runs = lineage_records["activities"]
    runs.rows["e1"] = {"_id": "e1", "subject": {"document": "d1"}, "vectors": [stored]}
    # A failed document's vectors are never searched, so they never refuse a query.
    runs.rows["e2"] = {"_id": "e2", "subject": {"document": "d2"}, "vectors": ["gemma@9"]}
    if served:
        assert await lineage.queried("fire exits", ["s"]) == [0.5]
    else:
        with pytest.raises(RuntimeError, match="indexed again with one model"):
            await lineage.queried("fire exits", ["s"])


async def test_a_query_is_refused_beside_entity_vectors_of_another_model(
    monkeypatch, lineage_records: dict
) -> None:
    from conftest import Records

    held = Records()
    held.rows = {"d1": {"_id": "d1", "space_id": "s", "status": "indexed"}}
    monkeypatch.setattr(lineage, "documents", held)
    monkeypatch.setattr(lineage, "embed_query", AsyncMock(return_value=([0.5], "gemma@1")))
    runs = lineage_records["activities"]
    runs.rows["e1"] = {"_id": "e1", "subject": {"document": "d1"}, "vectors": ["gemma@1"]}
    found = {"name": "entities", "vectors": ["gemma@9"]}
    # Another space's entities are not searched, so their model refuses no query here.
    runs.rows["other"] = {"_id": "other", "subject": {"space": "t"}} | found
    assert await lineage.queried("fire exits", ["s"]) == [0.5]
    runs.rows["e2"] = {"_id": "e2", "subject": {"space": "s"}} | found
    with pytest.raises(RuntimeError, match="indexed again with one model"):
        await lineage.queried("fire exits", ["s"])


async def test_an_entity_refresh_outside_any_stage_is_a_run_its_entities_name(
    monkeypatch, lineage_records: dict
) -> None:
    held = lineage_records["activities"]
    await held.insert_one(
        {"_id": "old", "subject": {"space": "s"}, "name": "entities", "duration_ms": 1}
    )
    await held.insert_one(
        {"_id": "sweep", "subject": {"space": "s"}, "name": "conflicts", "duration_ms": 1}
    )
    mention = {
        "name": "Acme",
        "surface": "Acme",
        "aliases": [],
        "type": "organization",
        "kind": None,
    }
    found = {"id": "ent_1", "space_id": "s", "mentions": [mention], "documents": ["d"]}
    written: dict = {}

    async def graph(query: str, **params: object) -> list[dict]:
        if query == graph_store.MENTIONED:
            return [{**found, "mention_ids": ["m1"]}]
        if query == graph_store.UPDATE_ENTITIES:
            written.update(params)
            return [{"id": "ent_1"}]
        if query == graph_store.SPACE_RUNS:
            return [{"runs": [written["activity"]]}]
        return []

    monkeypatch.setattr(graph_store, "rows", graph)
    monkeypatch.setattr(lineage, "embed_documents", AsyncMock(return_value=([[1.0]], "gemma")))
    await graph_store.refresh_entities(["ent_1"])
    run = held.rows[written["activity"]]
    assert (run["subject"], run["name"], run["vectors"]) == ({"space": "s"}, "entities", ["gemma"])
    # The earlier refresh no entity names goes, and the space's other runs stay.
    assert set(held.rows) == {written["activity"], "sweep"}
