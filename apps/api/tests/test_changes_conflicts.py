from knowledge_assistant.indexing.changes import Change, Changes, checked, differing, sentences
from knowledge_assistant.indexing.conflicts import Verdict, Verdicts, contradictions, pair_key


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
