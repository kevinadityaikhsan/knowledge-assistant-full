import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant import decisions
from knowledge_assistant.decisions import DecisionResult, NoulAnswer
from knowledge_assistant.indexing import changes, conflicts
from knowledge_assistant.indexing.changes import Change, Changes, differing, sentences, shown
from knowledge_assistant.indexing.conflicts import distinct, pair_key, unasked
from knowledge_assistant.usage.tracker import UsageTracker


def _chunks(*texts: str) -> list[dict]:
    return [{"text": text, "page_start": page} for page, text in enumerate(texts, 1)]


def _words(old: list[dict], new: list[dict]) -> list[tuple[str, str]]:
    """The wording of both versions in each differing run."""
    return [
        (" ".join(s.text for s in before), " ".join(s.text for s in after))
        for before, after in differing(sentences(old), sentences(new))
    ]


def test_only_differing_sentences_are_passed_on_with_their_page() -> None:
    old = _chunks("# Leave\n\nEmployees get 12 days. Leave is requested.", "Sick leave is paid.")
    new = _chunks("LEAVE\n\nEmployees get 15 days. Leave is requested.", "Sick leave is unpaid.")

    assert _words(old, new) == [
        ("Employees get 12 days.", "Employees get 15 days."),
        ("Sick leave is paid.", "Sick leave is unpaid."),
    ]
    runs = differing(sentences(old), sentences(new))
    assert [s.page for _, after in runs for s in after] == [1, 2]


def test_a_short_answer_turned_around_differs() -> None:
    old, new = (
        _chunks("Are visitors insured?\n\nYes.\n\n---"),
        _chunks("Are visitors insured?\n\nNo."),
    )

    assert _words(old, new) == [("Yes.", "No.")]


def test_a_paragraph_wrapped_over_lines_reads_as_one_on_a_single_line() -> None:
    wrapped = _chunks(
        "## Phones\nPupils may not\nuse phones at school.\n- in class\n  or at\nlunch"
    )
    single = _chunks("## Phones\nPupils may not use phones at school.\n- in class or at lunch")

    assert _words(wrapped, single) == []
    assert [s.text for s in sentences(wrapped)] == [
        "Phones",
        "Pupils may not use phones at school.",
        "- in class or at lunch",
    ]


def test_headings_list_items_and_table_rows_keep_their_own_lines() -> None:
    text = "# Claims\nSend them in\n1) by post\nb) by email\n| Role | Days |\n| Clerk | 5 |\nAsk HR"

    assert [s.text for s in sentences(_chunks(text))] == [
        "Claims",
        "Send them in",
        "1) by post",
        "b) by email",
        "Role Days",
        "Clerk 5",
        "Ask HR",
    ]


def test_printed_bullets_start_list_items_on_their_own_lines() -> None:
    text = "Reports are not required for:\n■■ medical treatment\n■■ armed forces on duty"

    assert [s.text for s in sentences(_chunks(text))] == [
        "Reports are not required for:",
        "■■ medical treatment",
        "■■ armed forces on duty",
    ]


def test_a_paragraph_label_and_a_footnote_number_stay_with_their_sentence() -> None:
    text = "31. Parental consent is not required. 25\n\n**32.** Staff decide. They record it."

    assert [s.text for s in sentences(_chunks(text))] == [
        "31. Parental consent is not required. 25",
        "32. Staff decide.",
        "They record it.",
    ]


def test_a_renumbered_paragraph_does_not_differ() -> None:
    old = _chunks(
        "**69.** Parental consent is not required.\n\n70. Staff allow time to eat.\n\n"
        "(2) Laporan dapat dilakukan secara lisan."
    )
    new = _chunks(
        "**70.** Parental consent is not required.\n\n71. Staff allow time to eat.\n\n"
        "(3) Laporan dapat dilakukan secara lisan."
    )

    assert _words(old, new) == []


def test_a_sentence_carries_the_heading_and_lead_in_it_stands_under() -> None:
    claims = "Cover page\n\n## Claims\nYou may not claim:\n\n- fines;\n- taxis;\n\nKeep receipts."

    assert [(s.text, s.under) for s in sentences(_chunks(claims, "## Pay\nMonthly."))] == [
        ("Cover page", ""),
        ("Claims", ""),
        ("You may not claim:", "Claims"),
        ("- fines;", "Claims You may not claim:"),
        ("- taxis;", "Claims You may not claim:"),
        ("Keep receipts.", "Claims"),
        ("Pay", ""),
        ("Monthly.", "Pay"),
    ]


def _change(previous: list[str], new: list[str]) -> Change:
    return Change(previous=previous, new=new, summary="It changed.")


def _shown(*found: Change) -> list[dict]:
    old = sentences(_chunks("Old one. Old two. Old three.", "Old four."))
    new = sentences(_chunks("New one. New two.", "New three."))
    return shown(list(found), old, new)


def test_a_change_shows_the_documents_own_sentences_and_what_kind_it_is() -> None:
    items = _shown(_change(["p2", "p0"], ["n1", "n2"]), _change([], ["n2"]), _change(["p3"], []))

    assert [(i["kind"], i["before"], i["after"], i["page"]) for i in items] == [
        ("changed", "Old one. … Old three.", "New two. New three.", 1),
        ("added", None, "New three.", 2),
        ("removed", "Old four.", None, 2),
    ]


@pytest.mark.parametrize("change", [_change(["p9"], []), _change(["n0"], []), _change([], [])])
def test_a_change_no_sentence_shows_fails_the_comparison(change: Change) -> None:
    with pytest.raises(ValueError, match="version comparison"):
        _shown(change)


def _reviewer(monkeypatch: pytest.MonkeyPatch, *answers: list[Change]) -> SimpleNamespace:
    """A review model that gives these answers in turn."""
    replies = [Changes(language="English", changes=answer) for answer in answers]
    model = SimpleNamespace(ainvoke=AsyncMock(side_effect=replies))
    built = SimpleNamespace(with_structured_output=lambda *_, **__: model)
    monkeypatch.setattr(changes, "chat_model", lambda *_, **__: built)
    return model


async def test_a_change_the_first_answer_leaves_out_is_asked_for_and_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _reviewer(monkeypatch, [_change(["p0"], ["n0"])], [_change([], ["n1"])])

    items = await changes.compare(
        _chunks("Claim in 30 days."), _chunks("Claim in 14 days. Keep receipts."), UsageTracker()
    )

    assert [item["after"] for item in items] == ["Claim in 14 days.", "Keep receipts."]
    asked = model.ainvoke.await_args.args[0]
    assert [role for role, _ in asked] == ["system", "human", "ai", "human"]
    assert json.loads(asked[2][1])["changes"][0]["new"] == ["n0"]


async def test_every_difference_of_a_long_document_reaches_the_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _reviewer(monkeypatch, [], [])
    old = [f"Rule {n} stays. Limit {n} is {n} days{' and more' * 300}." for n in range(90)]
    new = [text.replace("days", "weeks") for text in old]

    await changes.compare(_chunks(*old), _chunks(*new), UsageTracker())

    passages = json.loads(model.ainvoke.await_args_list[0].args[0][1][1])["passages"]
    assert len(passages) == 90
    assert passages[89]["new"] == {"n179": f"Limit 89 is 89 weeks{' and more' * 300}."}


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
    assert _words(old, new) == [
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
    assert _words(old, new) == [
        ("Absence of 10 sessions is reviewed.", "Absence of > 10 sessions is reviewed.")
    ]


def test_a_comparison_before_a_currency_or_after_a_colon_keeps_its_sign() -> None:
    from knowledge_assistant.knowledge.identity import unmarked

    assert unmarked("> $100 threshold") == "> $100 threshold"
    assert unmarked("> £50 fine") == "> £50 fine"
    found = sentences(_chunks("Rule: > average score"))
    assert [s.text for s in found] == ["Rule:", "> average score"]


async def test_table_row_passages_are_left_to_the_table_comparison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = SimpleNamespace(ainvoke=AsyncMock())
    monkeypatch.setattr(
        changes,
        "chat_model",
        lambda *_, **__: SimpleNamespace(with_structured_output=lambda *a, **k: model),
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
        "chunk_id": f"{document}: {statement}",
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


def test_a_stored_conflict_leaves_out_the_chunks_a_rebuild_replaces() -> None:
    found = {"entity": {"id": "e"}, "sides": [_rule("a", "Limit 1."), _rule("b", "Limit 2.")]}
    stored = conflicts.conflict_record("finance", found)["statements"]
    assert [set(side) for side in stored] == [
        {"document_id", "filename", "page", "statement", "quote"}
    ] * 2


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


async def test_a_rule_is_asked_about_with_its_neighbours_and_likely_ones_again_in_their_passages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads: list[dict] = []

    async def asked(payload: dict) -> DecisionResult:
        payloads.append(payload)
        given = {name: payload["state"][name] for name in payload["questions"]}
        # Passages can settle a likely pair either way, or be gone and leave it as it was.
        seen = {"Limit is 2.": 0.1, "Limit is 3.": 0.9}
        alone = {"Limit is 2.": 0.8, "Limit is 3.": 0.6, "Limit is 4.": 0.39, "Limit is 5.": 0.75}
        answers = {
            name: NoulAnswer(
                type="noul",
                noul=(seen if "passage" in other else alone).get(other["statement"], 0),
            )
            for name, other in given.items()
        }
        usage = {"input_tokens": 1, "output_tokens": 0}
        return DecisionResult(model="jev", answers=answers, usage=usage)

    async def rows(query: str, ids: list[str]) -> list[dict]:
        assert query == conflicts.PASSAGES
        return [
            {"id": key, "stands_in": {"section": "Limits", "passage": f"Of {key}"}}
            for key in ids
            if not key.endswith("5.")
        ]

    monkeypatch.setattr(decisions, "_asked", asked)
    monkeypatch.setattr(conflicts, "rows", rows)
    others = [_rule("b", f"Limit is {n}.") for n in range(1, conflicts.NEIGHBOURS + 1)]
    judged = await conflicts.judge(_rule("a", "Limit is 1."), others, UsageTracker())
    assert judged[:5] == pytest.approx([0, 0.45, 0.75, 0.39, 0.75])
    payload, again = payloads
    assert again["state"]["rule"] == {
        "document": "a.pdf",
        "section": "Limits",
        "passage": "Of a: Limit is 1.",
        "statement": "Limit is 1.",
    }
    assert [again["state"][name]["statement"] for name in again["questions"]] == [
        "Limit is 2.",
        "Limit is 3.",
        "Limit is 5.",
    ]
    assert payload["model"] == again["model"] == "decide_indexing"
    assert payload["state"]["rule"] == {"document": "a.pdf", "statement": "Limit is 1."}
    assert payload["state"]["other_3"] == {"document": "b.pdf", "statement": "Limit is 3."}
    assert payload["questions"]["other_3"]["instructions"].startswith("Does `other_3` contradict")
