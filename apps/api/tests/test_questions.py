from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant.indexing.suggest import Suggestion, Suggestions, checked, pick_facts
from knowledge_assistant.spaces import questions
from knowledge_assistant.spaces.questions import rank_next, round_robin


def _fact(predicate: str, subject: str = "ent_a", object_: str | None = None) -> dict:
    return {
        "statement": f"{predicate} fact.",
        "predicate": predicate,
        "subject": subject,
        "object": object_,
    }


def test_rules_come_before_table_values() -> None:
    facts = [_fact("has_value"), _fact("related_to"), _fact("approves"), _fact("has_deadline")]

    assert [fact["predicate"] for fact in pick_facts(facts)][:2] == ["approves", "has_deadline"]


def test_questions_need_real_facts_both_languages_and_no_repeats() -> None:
    facts = [_fact("approves", "ent_role", "ent_claim"), _fact("has_deadline", "ent_claim")]
    suggestions = Suggestions(
        language="en",
        questions=[
            Suggestion(en="Who approves a claim?", id="Siapa yang menyetujui klaim?", facts=[1]),
            Suggestion(en="Who approves a claim?", id="Siapa menyetujui klaim?", facts=[1]),
            Suggestion(en="When is it due?", id="Kapan batasnya?", facts=[9]),
            Suggestion(en="Tell me the deadline.", id="Kapan batasnya?", facts=[2]),
            Suggestion(en="When is a claim due?", id="Kapan batas klaim?", facts=[2, 1]),
        ],
    )

    kept = checked(suggestions, facts)

    assert [q["en"] for q in kept] == ["Who approves a claim?", "When is a claim due?"]
    assert kept[0]["entities"] == ["ent_claim", "ent_role"]


def test_starting_points_take_turns_between_documents() -> None:
    pools = [[{"en": "a1"}, {"en": "a2"}, {"en": "a3"}], [{"en": "b1"}]]

    assert [item["en"] for item in round_robin(pools, 3)] == ["a1", "b1", "a2"]


def test_next_questions_follow_the_passages_and_skip_what_was_asked() -> None:
    first, second = ObjectId(), ObjectId()
    found = [
        {
            "_id": second,
            "questions": [{"en": "Second doc?", "id": "Dok kedua?", "entities": ["ent_x"]}],
        },
        {
            "_id": first,
            "questions": [
                {"en": "Asked already?", "id": "Sudah ditanya?", "entities": ["ent_x"]},
                {"en": "Other topic?", "id": "Topik lain?", "entities": []},
                {"en": "About the passage?", "id": "Tentang bagian ini?", "entities": ["ent_x"]},
            ],
        },
    ]

    picked = rank_next(found, [str(first), str(second)], {"ent_x"}, ["asked already"], "id")

    assert picked == ["Tentang bagian ini?", "Dok kedua?", "Topik lain?"]


async def test_next_questions_stream_history_and_stop_after_all_candidates_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = ObjectId()
    found = [
        {
            "_id": document_id,
            "questions": [
                {"en": "Who approves?", "id": "Siapa menyetujui?", "entities": []},
                {"en": "When is it due?", "id": "Kapan batasnya?", "entities": []},
            ],
        }
    ]
    monkeypatch.setattr(
        questions,
        "documents",
        SimpleNamespace(find=lambda *_: SimpleNamespace(to_list=AsyncMock(return_value=found))),
    )
    monkeypatch.setattr(questions, "rows", AsyncMock(return_value=[]))

    async def history() -> AsyncIterator[str]:
        for _ in range(10_000):
            yield "Unrelated old question"
        yield "WHO APPROVES!!!"
        yield "Kapan batasnya..."
        raise AssertionError("History was consumed after every candidate was excluded")

    assert (
        await questions.next_questions(
            [{"document_id": str(document_id), "chunk_id": "chunk"}], history(), "en"
        )
        == []
    )
