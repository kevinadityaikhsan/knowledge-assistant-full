import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.clients.neo4j import vector_score
from knowledge_assistant.indexing import changes, conflicts
from knowledge_assistant.indexing.changes import Change, Changes, checked, differing, sentences
from knowledge_assistant.indexing.conflicts import Verdict, Verdicts, contradictions, pair_key
from knowledge_assistant.usage.tracker import UsageTracker


def _chunks(*texts: str) -> list[dict]:
    return [{"text": text, "page_start": page} for page, text in enumerate(texts, 1)]


def test_only_differing_sentences_are_passed_on_with_their_page() -> None:
    old = _chunks(
        "# Leave\n\nEmployees get 12 days. Leave is requested in the portal.", "Sick leave is paid."
    )
    new = _chunks(
        "LEAVE\n\nEmployees get 15 days. Leave is requested in the portal.", "Sick leave is paid."
    )

    passages = differing(sentences(old), sentences(new))

    assert [(p["before"], p["after"], p["page"]) for p in passages] == [
        ("Leave Employees get 12 days.", "LEAVE Employees get 15 days.", 1)
    ]


def test_the_same_wording_needs_no_review() -> None:
    chunks = _chunks("Employees get 12 days.")

    assert differing(sentences(chunks), sentences(chunks)) == []


def test_changes_must_quote_their_passage() -> None:
    passages = [{"before": "Employees get 12 days.", "after": "Employees get 15 days.", "page": 2}]
    changes = Changes(
        changes=[
            Change(
                kind="changed",
                summary="15 days now.",
                before="get 12 days",
                after="get 15 days",
                passage=1,
            ),
            Change(kind="added", summary="Invented.", before="", after="get 20 days", passage=1),
            Change(kind="changed", summary="Wrong passage.", before="12", after="15", passage=4),
        ]
    )

    kept = checked(changes, passages)

    assert [(item["summary"], item["page"]) for item in kept] == [("15 days now.", 2)]


def _pair(first: str, second: str, first_doc: str = "a", second_doc: str = "b") -> dict:
    return {
        "entity": {"id": "ent_x", "name": "Petty cash"},
        "first": {"id": "1", "predicate": "has_limit", "statement": first, "quote": first},
        "first_source": {"document_id": first_doc, "filename": "A.pdf", "page": 1},
        "second": {"id": "2", "predicate": "has_limit", "statement": second, "quote": second},
        "second_source": {"document_id": second_doc, "filename": "B.pdf", "page": 2},
    }


async def test_passage_changes_are_kept_when_the_tables_cannot_be_compared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    passage = {"kind": "changed", "summary": "Leave", "before": "12", "after": "15", "page": 1}
    monkeypatch.setattr(changes, "document_chunks", AsyncMock(return_value=_chunks("Old.")))
    monkeypatch.setattr(changes, "compare", AsyncMock(return_value=[passage]))
    monkeypatch.setattr(changes, "table_changes", AsyncMock(side_effect=ValueError("no source")))
    update = AsyncMock()
    monkeypatch.setattr(changes.documents, "update_one", update)
    previous = {"_id": "p", "filename": "a.xlsx", "processing": {"finished_at": None}}
    await changes.write_changes({"_id": "d"}, previous, [], UsageTracker())
    stored = update.await_args.args[1]["$set"]["changes"]
    assert stored["items"] == [passage] and stored["tables_compared"] is False


def test_a_conflict_is_the_same_whichever_side_comes_first() -> None:
    forward = _pair("Limit is 1,000,000.", "Limit is 2,000,000.")
    backward = _pair("Limit is 2,000,000.", "Limit is 1,000,000.", first_doc="b", second_doc="a")

    assert pair_key(forward) == pair_key(backward)


def test_only_contradictions_are_kept() -> None:
    pairs = [
        _pair("Limit is 1,000,000.", "Limit is 2,000,000."),
        _pair("Limit is 1,000,000.", "Same limit."),
    ]
    verdicts = Verdicts(
        verdicts=[
            Verdict(pair=1, verdict="contradict", explanation="Different limits."),
            Verdict(pair=2, verdict="consistent", explanation=""),
            Verdict(pair=9, verdict="contradict", explanation="No such pair."),
        ]
    )

    found = contradictions(verdicts, pairs)

    assert [item["explanation"] for item in found] == ["Different limits."]


@pytest.mark.parametrize("failed_batch", [1, 2])
async def test_failed_conflict_review_keeps_existing_open_records(
    monkeypatch: pytest.MonkeyPatch, failed_batch: int
) -> None:
    pairs = [_pair(f"Limit {n}.", f"Different {n}.") for n in range(16)]
    monkeypatch.setattr(conflicts, "rows", AsyncMock(side_effect=[pairs, []]))
    verdicts = Verdicts(
        verdicts=[
            Verdict(pair=n, verdict="contradict", explanation="Different limits.")
            for n in range(1, 16)
        ]
    )
    responses = [verdicts] * (failed_batch - 1) + [TimeoutError("Judge unavailable")]
    model = SimpleNamespace(ainvoke=AsyncMock(side_effect=responses))
    monkeypatch.setattr(
        conflicts,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    stored = SimpleNamespace(bulk_write=AsyncMock(), delete_many=AsyncMock())
    monkeypatch.setattr(conflicts, "conflicts", stored)
    with pytest.raises(TimeoutError, match="Judge unavailable"):
        await conflicts.find_conflicts("finance", None, UsageTracker(), replace_open=True)
    stored.bulk_write.assert_not_awaited()
    stored.delete_many.assert_not_awaited()


@pytest.mark.parametrize("write_fails", [False, True])
async def test_conflict_refresh_reconciles_only_after_successful_writes(
    monkeypatch: pytest.MonkeyPatch, write_fails: bool
) -> None:
    pair = _pair("Limit 1.", "Limit 2.")
    monkeypatch.setattr(conflicts, "rows", AsyncMock(side_effect=[[pair], []]))
    verdicts = Verdicts(
        verdicts=[Verdict(pair=1, verdict="contradict", explanation="Different limits.")]
    )
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=verdicts))
    monkeypatch.setattr(
        conflicts,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    stored = SimpleNamespace(
        bulk_write=AsyncMock(side_effect=RuntimeError("Write failed") if write_fails else None),
        delete_many=AsyncMock(),
        find=lambda *_: SimpleNamespace(to_list=AsyncMock(return_value=[])),
    )
    monkeypatch.setattr(conflicts, "conflicts", stored)
    if write_fails:
        with pytest.raises(RuntimeError, match="Write failed"):
            await conflicts.find_conflicts("finance", None, UsageTracker(), replace_open=True)
        stored.delete_many.assert_not_awaited()
    else:
        assert (
            await conflicts.find_conflicts("finance", None, UsageTracker(), replace_open=True) == 1
        )
        query = stored.delete_many.await_args.args[0]
        assert query["key"] == {"$in": []}
        assert query["status"] == "open" and query["space_id"] == "finance"
        assert "$lt" in query["found_at"]


@pytest.mark.parametrize("numbers", [[], [1], [1, 1], [1, 3]])
async def test_incomplete_or_duplicate_conflict_verdicts_preserve_findings(
    monkeypatch: pytest.MonkeyPatch, numbers: list[int]
) -> None:
    pairs = [_pair("A1", "B1"), _pair("A2", "B2")]
    monkeypatch.setattr(conflicts, "rows", AsyncMock(side_effect=[pairs, []]))
    result = Verdicts(
        verdicts=[Verdict(pair=n, verdict="consistent", explanation="") for n in numbers]
    )
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=result))
    monkeypatch.setattr(
        conflicts,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    stored = SimpleNamespace(bulk_write=AsyncMock(), delete_many=AsyncMock())
    monkeypatch.setattr(conflicts, "conflicts", stored)
    with pytest.raises(ValueError, match="one verdict per pair"):
        await conflicts.find_conflicts("finance", None, UsageTracker(), replace_open=True)
    stored.bulk_write.assert_not_awaited()
    stored.delete_many.assert_not_awaited()


@pytest.mark.parametrize("still_stated", [True, False])
async def test_conflict_refresh_keeps_unreviewed_conflicts_whose_statements_remain(
    monkeypatch: pytest.MonkeyPatch, still_stated: bool
) -> None:
    reviewed, omitted = _pair("A1", "B1"), _pair("A2", "B2")
    records = {pair_key(reviewed): "open", pair_key(omitted): "open", "dismissed": "dismissed"}
    stored = [
        {
            "key": pair_key(pair),
            "statements": [
                {"statement": pair["first"]["statement"], "document_id": "a"},
                {"statement": pair["second"]["statement"], "document_id": "b"},
            ],
        }
        for pair in (reviewed, omitted)
    ]
    # A rebuild that reworded the omitted pair's statement leaves its conflict unstated.
    stated = [{"key": item["key"], "stated": still_stated} for item in stored]
    monkeypatch.setattr(conflicts, "rows", AsyncMock(side_effect=[[reviewed], [], stated]))
    result = Verdicts(verdicts=[Verdict(pair=1, verdict="consistent", explanation="")])
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=result))
    monkeypatch.setattr(
        conflicts,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )

    async def delete(query: dict) -> None:
        for key in query["key"]["$in"]:
            if records.get(key) == query["status"]:
                records.pop(key)

    monkeypatch.setattr(
        conflicts,
        "conflicts",
        SimpleNamespace(
            delete_many=delete,
            find=lambda *_: SimpleNamespace(to_list=AsyncMock(return_value=stored)),
        ),
    )
    assert await conflicts.find_conflicts("finance", None, UsageTracker(), replace_open=True) == 0
    expected = {pair_key(omitted): "open"} if still_stated else {}
    assert records == {**expected, "dismissed": "dismissed"}


def test_a_comparison_keeps_its_sign_and_a_blockquote_marker_does_not() -> None:
    from knowledge_assistant.knowledge.identity import squash

    assert squash("> Pupils **must** attend.") == squash("Pupils must attend.")
    assert squash("Absence > 10% is persistent.") != squash("Absence 10% is persistent.")
    assert squash("> 10 sessions") != squash("10 sessions")
    old = _chunks("> Absence > 10% is persistent.\n>= 5 sessions are flagged.")
    new = _chunks("Absence 10% is persistent.\n5 sessions are flagged.")
    passages = differing(sentences(old), sentences(new))
    assert [(p["before"], p["after"]) for p in passages] == [
        (
            "Absence > 10% is persistent. >= 5 sessions are flagged.",
            "Absence 10% is persistent. 5 sessions are flagged.",
        )
    ]


def test_an_edition_turning_10_into_more_than_10_is_a_change() -> None:
    old, new = (
        _chunks("Absence of 10 sessions is reviewed."),
        _chunks("Absence of > 10 sessions is reviewed."),
    )
    assert [(p["before"], p["after"]) for p in differing(sentences(old), sentences(new))] == [
        ("Absence of 10 sessions is reviewed.", "Absence of > 10 sessions is reviewed.")
    ]


def test_a_comparison_before_a_currency_or_after_a_colon_keeps_its_sign() -> None:
    from knowledge_assistant.knowledge.identity import unmarked

    assert unmarked("> $100 threshold") == "> $100 threshold"
    assert unmarked("> £50 fine") == "> £50 fine"
    assert sentences(_chunks("Rule: > average score")) == [("Rule:", 1), ("> average score", 1)]


async def test_conflict_batches_are_judged_together_within_the_concurrency_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pairs = [_pair(f"Limit {n}.", f"Different {n}.") for n in range(4 * conflicts.PAIRS_PER_CALL)]
    monkeypatch.setattr(conflicts, "rows", AsyncMock(side_effect=[pairs, []]))
    monkeypatch.setattr(conflicts.settings, "llm_concurrency", 3)
    running, peak = 0, 0

    async def judge(messages: list, **_: object) -> Verdicts:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        listed = json.loads(messages[1][1])["pairs"]
        return Verdicts(
            verdicts=[Verdict(pair=p["pair"], verdict="consistent", explanation="") for p in listed]
        )

    model = SimpleNamespace(ainvoke=judge)
    monkeypatch.setattr(
        conflicts,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    monkeypatch.setattr(conflicts, "conflicts", SimpleNamespace(bulk_write=AsyncMock()))
    assert await conflicts.find_conflicts("finance", None, UsageTracker()) == 0
    assert peak == 3


async def test_table_row_passages_are_left_to_the_table_comparison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = SimpleNamespace(ainvoke=AsyncMock())
    monkeypatch.setattr(
        changes,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    rows = {"kind": "rows", "page_start": 1}
    old = [{**rows, "text": 'A2="Taxi allowed after nine in the evening for staff."'}]
    new = [{**rows, "text": 'A2="Taxi allowed after ten in the evening for staff."'}]
    assert await changes.compare(old, new, UsageTracker()) == []
    model.ainvoke.assert_not_awaited()


async def test_similar_statements_are_searched_at_neo4j_score_for_their_cosine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    searched = AsyncMock(side_effect=[[], []])
    monkeypatch.setattr(conflicts, "rows", searched)
    await conflicts.find_conflicts("space", None, UsageTracker())
    assert searched.await_args_list[1].kwargs["similar"] == vector_score(conflicts.SIMILAR)
