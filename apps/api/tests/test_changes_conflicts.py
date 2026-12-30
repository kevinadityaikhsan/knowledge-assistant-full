import json
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from held import with_statements
from pymongo import DeleteMany

from knowledge_assistant import decisions
from knowledge_assistant.decisions import DecisionResult, NoulAnswer
from knowledge_assistant.indexing import changes, conflicts
from knowledge_assistant.indexing.changes import Change, Changes, differing, sentences, shown
from knowledge_assistant.indexing.conflicts import distinct, pair_key, unasked
from knowledge_assistant.lineage import acting, answer_of
from knowledge_assistant.usage.tracker import UsageTracker


def _chunks(*texts: str) -> list[dict]:
    return with_statements([{"text": t, "page_start": n} for n, t in enumerate(texts, 1)])


def _words(old: list[dict], new: list[dict]) -> list[tuple[str, str]]:
    """The wording of both versions in each differing run."""
    return [
        (" ".join(s.text for s in before), " ".join(s.text for s in after))
        for before, after in differing(sentences(old), sentences(new))
    ]


def test_only_differing_sentences_are_passed_on_with_their_page() -> None:
    old = _chunks(
        "<h1>Leave</h1><p>Employees get 12 days. Leave is requested.</p>",
        "<p>Sick leave is paid.</p>",
    )
    new = _chunks(
        "<p>LEAVE</p><p>Employees get 15 days. Leave is requested.</p>",
        "<p>Sick leave is unpaid.</p>",
    )

    assert _words(old, new) == [
        ("Employees get 12 days.", "Employees get 15 days."),
        ("Sick leave is paid.", "Sick leave is unpaid."),
    ]
    runs = differing(sentences(old), sentences(new))
    assert [s.page for _, after in runs for s in after] == [1, 2]


def test_a_short_answer_turned_around_differs() -> None:
    old, new = (
        _chunks("<p>Are visitors insured?</p><p>Yes.</p><hr>"),
        _chunks("<p>Are visitors insured?</p><p>No.</p>"),
    )

    assert _words(old, new) == [("Yes.", "No.")]


def test_a_renumbered_paragraph_does_not_differ() -> None:
    def page(*labels: str) -> list[dict]:
        texts = ("Parental consent is not required.", "Laporan dapat dilakukan secara lisan.")
        held = [
            {"kind": "paragraph", "label": label, "text": text, "block": n, "leads": False}
            for n, (label, text) in enumerate(zip(labels, texts, strict=True))
        ]
        return [{"text": "", "page_start": 1, "statements": json.dumps(held)}]

    assert _words(page("**69.**", "(2)"), page("70.", "(3)")) == []


def test_a_sentence_carries_the_heading_and_lead_in_it_stands_under() -> None:
    claims = (
        "<p>Cover page</p><h2>Claims</h2><p>You may not claim:</p>"
        "<ul><li>fines;</li><li>taxis;</li></ul><p>Keep receipts.</p>"
    )

    assert [
        (s.text, s.under) for s in sentences(_chunks(claims, "<h2>Pay</h2><p>Monthly.</p>"))
    ] == [
        ("Cover page", ""),
        ("Claims", ""),
        ("You may not claim:", "Claims"),
        ("fines;", "Claims You may not claim:"),
        ("taxis;", "Claims You may not claim:"),
        ("Keep receipts.", "Claims"),
        ("Pay", ""),
        ("Monthly.", "Pay"),
    ]


def test_a_lead_in_covers_the_paragraph_right_after_it_and_no_later_one() -> None:
    owner = (
        "<p>This is the policy statement of:</p><p>Daly Response Alarm Systems</p>"
        "<p>It is signed.</p>"
    )
    cover = "<p>Of which:</p><ul><li>falls;</li></ul><p>£17.6 billion</p><p>Note:</p>"

    assert [(s.text, s.under) for s in sentences(_chunks(owner, cover, "<p>Smith Ltd</p>"))] == [
        ("This is the policy statement of:", ""),
        ("Daly Response Alarm Systems", "This is the policy statement of:"),
        ("It is signed.", ""),
        ("Of which:", ""),
        ("falls;", "Of which:"),
        ("£17.6 billion", ""),
        ("Note:", ""),
        ("Smith Ltd", "Note:"),
    ]


def _change(previous: list[str], new: list[str]) -> Change:
    return Change(previous=previous, new=new, summary="It changed.")


def _shown(*found: Change) -> list[dict]:
    old = sentences(_chunks("<p>Old one. Old two. Old three.</p>", "<p>Old four.</p>"))
    new = sentences(_chunks("<p>New one. New two.</p>", "<p>New three.</p>"))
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
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    model = _reviewer(monkeypatch, [_change(["p0"], ["n0"])], [_change([], ["n1"])])

    items, answer = await changes.compare(
        _chunks("<p>Claim in 30 days.</p>"),
        _chunks("<p>Claim in 14 days. Keep receipts.</p>"),
        UsageTracker(),
    )

    assert [item["after"] for item in items] == ["Claim in 14 days.", "Keep receipts."]
    asked = model.ainvoke.await_args.args[0]
    assert [role for role, _ in asked] == ["system", "human", "ai", "human"]
    assert json.loads(asked[2][1])["changes"][0]["new"] == ["n0"]
    # Both calls make one answer, kept with what each gave.
    kept = lineage_records["answers"].rows[answer]
    assert kept["task"] == "review" and len(kept["answer"]) == 2


async def test_a_refused_comparison_is_handed_back_whole_with_its_faults(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    unknown, right = [_change(["p0"], ["n7"])], [_change(["p0"], ["n0"])]
    model = _reviewer(monkeypatch, unknown, [], right)

    items, answer = await changes.compare(
        _chunks("<p>Claim in 30 days.</p>"), _chunks("<p>Claim in 14 days.</p>"), UsageTracker()
    )

    assert [item["after"] for item in items] == ["Claim in 14 days."]
    asked = model.ainvoke.await_args.args[0]
    assert json.loads(asked[2][1])["changes"][0]["new"] == ["n7"]
    assert "neither version holds" in asked[3][1] and "'n7'" in asked[3][1]
    # The refused list and its rest stay in the kept answer's tries, before the list put right.
    assert len(lineage_records["answers"].rows[answer]["tries"]) == 2


async def test_every_difference_of_a_long_document_reaches_the_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _reviewer(monkeypatch, [], [])
    old = [f"<p>Rule {n} stays. Limit {n} is {n} days{' and more' * 300}.</p>" for n in range(90)]
    new = [text.replace("days", "weeks") for text in old]

    await changes.compare(_chunks(*old), _chunks(*new), UsageTracker())

    passages = json.loads(model.ainvoke.await_args_list[0].args[0][1][1])["passages"]
    assert len(passages) == 90
    assert passages[89]["new"] == {"n179": f"Limit 89 is 89 weeks{' and more' * 300}."}


async def test_a_worksheets_passage_change_names_the_sheet_of_the_version_that_holds_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = {"summary": "Leave", "before": "12", "after": "15", "page": 1}
    kinds = [{"kind": kind, **found} for kind in ("changed", "removed")]
    old, new = ([{**c, "worksheet": name} for c in _chunks("Text.")] for name in ("Old", "New"))
    monkeypatch.setattr(changes, "document_chunks", AsyncMock(return_value=old))
    monkeypatch.setattr(changes, "compare", AsyncMock(return_value=(kinds, "review-answer")))
    compared = AsyncMock(return_value=[])
    monkeypatch.setattr(changes, "table_changes", compared)
    update = AsyncMock()
    monkeypatch.setattr(changes.documents, "update_one", update)
    previous = {"_id": "p", "filename": "a.xlsx", "processing": {"finished_at": None}}
    with acting("compare-run"):
        await changes.write_changes({"_id": "d"}, previous, new, UsageTracker())
    stored = update.await_args.args[1]["$set"]["changes"]["items"]
    # The changes point to the activity that compared the two editions.
    assert update.await_args.args[1]["$set"]["changes_activity"] == "compare-run"
    assert update.await_args.args[1]["$set"]["changes_answer"] == "review-answer"
    assert [(i["kind"], i["worksheet"]) for i in stored] == [("changed", "New"), ("removed", "Old")]
    assert compared.await_args.args[2:] == ({"Old"}, {"New"})


async def test_a_version_whose_tables_cannot_be_compared_fails_its_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    passage = {"kind": "changed", "summary": "Leave", "before": "12", "after": "15", "page": 1}
    monkeypatch.setattr(changes, "document_chunks", AsyncMock(return_value=_chunks("Old.")))
    monkeypatch.setattr(changes, "compare", AsyncMock(return_value=([passage], "answer")))
    monkeypatch.setattr(changes, "table_changes", AsyncMock(side_effect=ValueError("no source")))
    update = AsyncMock()
    monkeypatch.setattr(changes.documents, "update_one", update)
    previous = {"_id": "p", "filename": "a.xlsx", "processing": {"finished_at": None}}
    with pytest.raises(ValueError, match="no source"):
        await changes.write_changes({"_id": "d"}, previous, [], UsageTracker())
    # A review missing its tables is never saved as if it were whole.
    update.assert_not_awaited()


def test_a_comparison_sign_changes_what_a_sentence_says() -> None:
    from knowledge_assistant.shared.text import squash

    assert squash("Pupils <b>must</b> attend.") == squash("Pupils must attend.")
    assert squash("Absence > 10% is persistent.") != squash("Absence 10% is persistent.")
    assert squash("> 10 sessions") != squash("10 sessions")
    assert (
        _words(_chunks("<p>Pupils <b>must</b> attend.</p>"), _chunks("<p>Pupils must attend.</p>"))
        == []
    )
    old, new = (
        _chunks("<p>&gt; ULN needs another test.</p>"),
        _chunks("<p>ULN needs another test.</p>"),
    )
    assert _words(old, new) == [("> ULN needs another test.", "ULN needs another test.")]


def test_an_edition_turning_10_into_more_than_10_is_a_change() -> None:
    old, new = (
        _chunks("<p>Absence of 10 sessions is reviewed.</p>"),
        _chunks("<p>Absence of &gt; 10 sessions is reviewed.</p>"),
    )
    assert _words(old, new) == [
        ("Absence of 10 sessions is reviewed.", "Absence of > 10 sessions is reviewed.")
    ]


def _dosing(*doses: str, columns: tuple[str, str] = ("30-49 ml/min", "CRRT")) -> str:
    head = "".join(f"<th>{column}</th>" for column in ("Drug", *columns))
    values = "".join(f"<td>{dose}</td>" for dose in doses)
    return f'<table><tr>{head}</tr><tr><th scope="row">Linezolid</th>{values}</tr></table>'


def test_a_changed_cell_shows_its_titles_and_a_value_moved_to_another_title_differs() -> None:
    old = _chunks(_dosing("600 mg", "600 mg Q12h"))
    new = _chunks(_dosing("600 mg", "300 mg Q12h"))
    assert _words(old, new) == [("Linezolid · CRRT: 600 mg Q12h", "Linezolid · CRRT: 300 mg Q12h")]
    swapped = _chunks(_dosing("600 mg", "600 mg Q12h", columns=("CRRT", "30-49 ml/min")))
    assert len(_words(old, swapped)) == 1


def test_a_sentence_shows_the_signs_its_page_prints() -> None:
    lines = (
        "<p>Rule: &gt; average score</p>",
        "<ul><li>&gt;=18 years</li><li>2*500 mg</li></ul>",
        "<p>&gt; $100 is a <b>high</b> price.</p>",
    )
    assert [s.text for s in sentences(_chunks(*lines))] == [
        "Rule:",
        "> average score",
        ">=18 years",
        "2*500 mg",
        "> $100 is a high price.",
    ]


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
    assert await changes.compare(old, new, UsageTracker()) == ([], None)
    model.ainvoke.assert_not_awaited()


def _rule(document: str, statement: str) -> dict:
    return {
        "document_id": document,
        "filename": f"{document}.pdf",
        "page": 1,
        "worksheet": None,
        "statement": statement,
        "quotes": json.dumps([{"text": statement, "before": "", "after": ""}]),
        "chunk_id": f"{document}: {statement}",
    }


@pytest.fixture(autouse=True)
def conflicts_run() -> Iterator[None]:
    """The checks run inside a run, as the conflicts stage and a space's sweep each are."""
    with acting("conflicts-run"):
        yield


def _near(rule: dict, *others: dict) -> dict:
    return {"entity": {"id": "ent_x", "name": "Petty cash"}, "rule": rule, "near": list(others)}


class Stored:
    """The conflicts collection, holding open and dismissed records by key."""

    def __init__(self, records: dict[str, str] | None = None, fails: bool = False) -> None:
        self.records = records or {}
        self.sides: list[dict] = []
        self.written: list[dict] = []
        self.fails = fails

    async def bulk_write(self, updates: list) -> None:
        if self.fails:
            raise RuntimeError("Write failed")
        for update in updates:
            if isinstance(update, DeleteMany):
                await self.delete_many(update._filter)
                continue
            self.records.setdefault(update._filter["key"], "open")
            self.written.append(update._doc["$set"])

    async def delete_many(self, query: dict) -> None:
        # Every record a test stores belongs to the space and the document checked.
        keys = query["key"]
        held = [k for k, v in self.records.items() if v == query["status"]]
        gone = [k for k in held if k in keys["$in"]] if "$in" in keys else []
        gone += [k for k in held if k not in keys["$nin"]] if "$nin" in keys else []
        for key in gone:
            self.records.pop(key)

    def find(self, *_: object) -> SimpleNamespace:
        return SimpleNamespace(to_list=AsyncMock(return_value=self.sides))


def _judged(
    monkeypatch: pytest.MonkeyPatch, found: list[dict], chances: dict[str, float | Exception]
) -> list[tuple[str, list[str]]]:
    """Gives `found` as the near rules and each statement its chance, and records what is asked."""
    asked: list[tuple[str, list[str]]] = []

    async def judge(rule: dict, others: list[dict], _: UsageTracker) -> list[tuple]:
        asked.append((rule["statement"], [other["statement"] for other in others]))
        for other in others:
            if isinstance(chance := chances.get(other["statement"], 0.0), Exception):
                raise chance
        return [(chances.get(o["statement"], 0.0), [answer_of("r", "other_1")]) for o in others]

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


def test_a_stored_conflict_names_the_passage_each_statement_stands_in_and_its_quotes() -> None:
    found = {"entity": {"id": "e"}, "sides": [_rule("a", "Limit 1."), _rule("b", "Limit 2.")]}
    stored = conflicts.conflict_record("finance", found)["statements"]
    assert [set(side) for side in stored] == [
        {"document_id", "filename", "page", "worksheet", "statement", "quotes", "chunk_id"}
    ] * 2
    # A passage keeps its id for as long as its document lives, as a rebuild keeps its passages.
    assert stored[0]["chunk_id"] == "a: Limit 1."
    assert stored[0]["quotes"] == [{"text": "Limit 1.", "before": "", "after": ""}]


async def test_only_the_rules_judged_to_contradict_are_stored(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    rule, against, beside = _rule("a", "Limit 1."), _rule("b", "Limit 2."), _rule("b", "Receipts.")
    _judged(monkeypatch, [_near(rule, against, beside)], {"Limit 2.": 0.7, "Receipts.": 0.69})
    stored = Stored()
    monkeypatch.setattr(conflicts, "conflicts", stored)
    assert await conflicts.find_conflicts("finance", "a", UsageTracker()) == 1
    assert stored.records == {pair_key(rule, against): "open"}
    # The conflict names its run, and each pair judged is a decision, kept or not.
    assert stored.written[0]["activity"] == "conflicts-run"
    made = {d["subject"]["pair"]: d for d in lineage_records["decisions"].rows.values()}
    assert made[pair_key(rule, against)]["outcome"] is True
    assert made[pair_key(rule, beside)]["outcome"] is False
    assert made[pair_key(rule, beside)]["subject"]["documents"] == ["a", "b"]
    assert made[pair_key(rule, beside)]["cutoff"] == conflicts.CONTRADICTS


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

    async def asked(payload: dict, tries: list | None = None) -> DecisionResult:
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
        result = DecisionResult(model="jev", answers=answers, usage=usage)
        if tries is not None:
            tries.append(result.model_dump(mode="json", include={"model", "answers"}))
        return result

    async def rows(query: str, ids: list[str]) -> list[dict]:
        assert query == conflicts.PASSAGES
        return [
            {"id": key, "stands_in": {"section": "Limits", "passage": f"Of {key}"}}
            for key in ids
            if not key.endswith("5.")
        ]

    monkeypatch.setattr(decisions, "_ask", asked)
    monkeypatch.setattr(conflicts, "rows", rows)
    others = [_rule("b", f"Limit is {n}.") for n in range(1, conflicts.NEIGHBOURS + 1)]
    judged = await conflicts.judge(_rule("a", "Limit is 1."), others, UsageTracker())
    assert [chance for chance, _ in judged][:5] == pytest.approx([0, 0.45, 0.75, 0.39, 0.75])
    # A chance read twice rests on both answers, the statement alone and in its passage.
    assert [len(rests_on) for _, rests_on in judged][:5] == [1, 2, 2, 1, 2]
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


async def test_a_documents_check_replaces_the_open_conflicts_an_earlier_attempt_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rule, other = _rule("a", "Limit 1."), _rule("b", "Limit 2.")
    found = pair_key(rule, other)
    stored = Stored({"from-a-failed-attempt": "open", "dismissed": "dismissed"})
    _judged(monkeypatch, [_near(rule, other)], {"Limit 2.": 0.9})
    monkeypatch.setattr(conflicts, "conflicts", stored)
    assert await conflicts.find_conflicts("finance", "a", UsageTracker()) == 1
    # A pair only a failed attempt found goes, while an admin's dismissal stays.
    assert stored.records == {"dismissed": "dismissed", found: "open"}
