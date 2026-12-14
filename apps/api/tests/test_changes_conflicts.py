from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant import decisions
from knowledge_assistant.decisions import DecisionResult, NoulAnswer
from knowledge_assistant.indexing import changes, conflicts
from knowledge_assistant.indexing.changes import Change, Changes, checked, differing, sentences
from knowledge_assistant.indexing.conflicts import distinct, pair_key, unasked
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


def _rule(document: str, statement: str) -> dict:
    return {
        "document_id": document,
        "filename": f"{document}.pdf",
        "page": 1,
        "statement": statement,
        "quote": statement,
    }


def _near(rule: dict, *others: dict) -> dict:
    return {"entity": {"id": "ent_x", "name": "Petty cash"}, "rule": rule, "near": list(others)}


class Stored:
    """The conflicts collection, holding open and dismissed records by key."""

    def __init__(self, records: dict[str, str] | None = None, fails: bool = False) -> None:
        self.records = records or {}
        self.sides: list[dict] = []
        self.fails = fails

    async def bulk_write(self, updates: list) -> None:
        if self.fails:
            raise RuntimeError("Write failed")
        for update in updates:
            self.records.setdefault(update._filter["key"], "open")

    async def delete_many(self, query: dict) -> None:
        assert "$lt" in query["found_at"] and query["space_id"] == "finance"
        for key in query["key"]["$in"]:
            if self.records.get(key) == query["status"]:
                self.records.pop(key)

    def find(self, *_: object) -> SimpleNamespace:
        return SimpleNamespace(to_list=AsyncMock(return_value=self.sides))


def _judged(
    monkeypatch: pytest.MonkeyPatch, found: list[dict], chances: dict[str, float | Exception]
) -> list[tuple[str, list[str]]]:
    """Gives `found` as the near rules and each statement its chance, and records what is asked."""
    asked: list[tuple[str, list[str]]] = []

    async def judge(rule: dict, others: list[dict], _: UsageTracker) -> list[float]:
        asked.append((rule["statement"], [other["statement"] for other in others]))
        for other in others:
            if isinstance(chance := chances.get(other["statement"], 0.0), Exception):
                raise chance
        return [chances.get(other["statement"], 0.0) for other in others]

    monkeypatch.setattr(conflicts, "rows", AsyncMock(side_effect=[found, []]))
    monkeypatch.setattr(conflicts, "judge", judge)
    return asked


def test_a_conflict_is_the_same_whichever_side_comes_first() -> None:
    first, second = _rule("a", "Limit is  1."), _rule("b", "limit is 2.")
    assert pair_key(first, second) == pair_key(second, first)
    assert pair_key(first, second) != pair_key(first, _rule("c", "Limit is 2."))


def test_a_pair_near_from_both_sides_is_judged_once() -> None:
    a, b, c = _rule("a", "Limit is 1."), _rule("b", "Limit is 2."), _rule("b", "Keep receipts.")
    found = unasked([_near(a, b, dict(b), c), _near(b, a)])
    assert [(row["rule"], list(row["near"].values())) for row in found] == [(a, [b, c])]


def test_a_contradiction_stated_in_several_places_is_one_conflict() -> None:
    new, again = _rule("a", "It begins at 15%."), _rule("a", "15% is persistent.")
    old, note = _rule("b", "It begins at 10%."), _rule("b", "10% is persistent.")
    elsewhere = _rule("c", "It begins at 10%.")
    pairs = [(0.8, new, old), (0.9, new, note), (0.75, again, old), (0.8, new, elsewhere)]
    found = distinct([{"chance": chance, "sides": [a, b]} for chance, a, b in pairs])
    assert [item["sides"] for item in found] == [[new, note], [new, elsewhere]]


async def test_only_the_rules_judged_to_contradict_are_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rule, against, beside = _rule("a", "Limit 1."), _rule("b", "Limit 2."), _rule("b", "Receipts.")
    _judged(monkeypatch, [_near(rule, against, beside)], {"Limit 2.": 0.7, "Receipts.": 0.69})
    stored = Stored()
    monkeypatch.setattr(conflicts, "conflicts", stored)
    assert await conflicts.find_conflicts("finance", "a", UsageTracker()) == 1
    assert stored.records == {pair_key(rule, against): "open"}


@pytest.mark.parametrize("fault", ["judge", "write"])
async def test_a_failed_review_keeps_the_stored_conflicts(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    rules = [_rule("a", "Limit 1."), _rule("a", "Limit 3.")]
    near = [_near(rules[0], _rule("b", "Limit 2.")), _near(rules[1], _rule("b", "Limit 4."))]
    down = TimeoutError("Judge unavailable") if fault == "judge" else 0.0
    _judged(monkeypatch, near, {"Limit 2.": 0.9, "Limit 4.": down})
    before = {pair_key(rules[1], _rule("b", "Limit 4.")): "open"}
    stored = Stored(dict(before), fails=True)
    monkeypatch.setattr(conflicts, "conflicts", stored)
    with pytest.raises((TimeoutError, RuntimeError), match=r"Judge unavailable|Write failed"):
        await conflicts.find_conflicts("finance", None, UsageTracker(), replace_open=True)
    assert stored.records == before


@pytest.mark.parametrize("still_stated", [True, False])
async def test_a_refresh_clears_what_no_longer_contradicts_or_is_no_longer_stated(
    monkeypatch: pytest.MonkeyPatch, still_stated: bool
) -> None:
    rule, agreed, unseen = _rule("a", "A1"), _rule("b", "B1"), _rule("b", "B2")
    reviewed, omitted = pair_key(rule, agreed), pair_key(rule, unseen)
    stored = Stored({reviewed: "open", omitted: "open", "dismissed": "dismissed"})
    stored.sides = [{"key": omitted, "statements": [rule, unseen]}]
    _judged(monkeypatch, [_near(rule, agreed)], {"B1": 0.1})
    # A rebuild that reworded the omitted pair's statement leaves its conflict unstated.
    stated = [{"key": omitted, "stated": still_stated}]
    monkeypatch.setattr(conflicts, "rows", AsyncMock(side_effect=[[_near(rule, agreed)], stated]))
    monkeypatch.setattr(conflicts, "conflicts", stored)
    assert await conflicts.find_conflicts("finance", None, UsageTracker(), replace_open=True) == 0
    expected = {omitted: "open"} if still_stated else {}
    assert stored.records == {**expected, "dismissed": "dismissed"}


async def test_a_rule_is_asked_about_with_its_neighbours_behind_waiting_chats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads: list[dict] = []

    async def asked(payload: dict) -> DecisionResult:
        payloads.append(payload)
        answers = {
            name: NoulAnswer(
                type="noul", noul=0.9 if "2" in payload["state"][name]["statement"] else 0
            )
            for name in payload["questions"]
        }
        usage = {"input_tokens": 1, "output_tokens": 0}
        return DecisionResult(model="jev", answers=answers, usage=usage)

    monkeypatch.setattr(decisions, "_asked", asked)
    others = [_rule("b", f"Limit is {n}.") for n in range(1, conflicts.NEIGHBOURS + 1)]
    judged = await conflicts.judge(_rule("a", "Limit is 1."), others, UsageTracker())
    assert [n for n, chance in enumerate(judged, 1) if chance] == [2, 12]
    [payload] = payloads
    assert payload["model"] == "decide_indexing"
    assert payload["state"]["rule"] == {"document": "a.pdf", "statement": "Limit is 1."}
    assert payload["state"]["other_3"] == {"document": "b.pdf", "statement": "Limit is 3."}
    assert payload["questions"]["other_3"]["instructions"].startswith("Does `other_3` contradict")
