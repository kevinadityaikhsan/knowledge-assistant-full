from collections.abc import AsyncIterator
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from pydantic import ValidationError

from knowledge_assistant.chat import stream
from knowledge_assistant.decisions import NoulAnswer
from knowledge_assistant.indexing import suggest
from knowledge_assistant.indexing.suggest import Suggestion, Suggestions, checked, pick_facts
from knowledge_assistant.spaces import questions
from knowledge_assistant.spaces.questions import rank_next, round_robin
from knowledge_assistant.usage.tracker import UsageTracker
from knowledge_assistant.users import router as users_router


def _fact(subject: str = "ent_a", object_: str | None = None) -> dict:
    return {"statement": "A fact.", "subject": subject, "object": object_}


@pytest.mark.parametrize("count", [0, 3, 60, 61, 119, 1265])
def test_questions_are_written_from_facts_of_the_whole_document(count: int) -> None:
    picked = pick_facts(list(range(count)))

    assert len(picked) == min(count, 60) == len(set(picked))
    gaps = [after - before for before, after in pairwise([*picked, count])]
    assert all(1 <= gap <= count // 60 + 1 for gap in gaps)


def test_questions_need_real_facts_both_languages_and_no_repeats() -> None:
    facts = [_fact("ent_role", "ent_claim"), _fact("ent_claim")]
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


async def test_saving_a_language_returns_the_account_in_it(monkeypatch: pytest.MonkeyPatch) -> None:
    saved = AsyncMock()
    monkeypatch.setattr(users_router, "users", SimpleNamespace(update_one=saved))
    monkeypatch.setattr(users_router, "me", AsyncMock(side_effect=lambda user: user))
    user = {"_id": ObjectId(), "suggestion_language": "en"}
    shown = await users_router.update_me(users_router.Preferences(suggestion_language="id"), user)
    assert shown["suggestion_language"] == "id"
    assert saved.await_args.args[1]["$set"]["suggestion_language"] == "id"
    for wrong in ({"suggestion_language": "auto"}, {"suggestion_language": "id", "role": "admin"}):
        with pytest.raises(ValidationError):
            users_router.Preferences.model_validate(wrong)


async def test_a_question_whose_languages_differ_or_that_yes_or_no_answers_is_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    asked: list[dict] = []
    # Pair 1 is alike and open, pair 2 asks two different things, and pair 3 is yes or no.
    chances = {"alike_1": 0.84, "closed_1": 0.07, "alike_2": 0.66, "closed_2": 0.07}
    chances |= {"alike_3": 0.96, "closed_3": 0.44}

    async def decide(payload: dict, config: dict) -> SimpleNamespace:
        asked.append(payload)
        answers = {
            name: NoulAnswer(type="noul", noul=chances[name]) for name in payload["questions"]
        }
        return SimpleNamespace(answers=answers)

    monkeypatch.setattr(suggest, "decide", SimpleNamespace(ainvoke=decide))
    questions = [
        {"en": "Who approves leave?", "id": "Siapa yang menyetujui cuti?", "entities": []},
        {"en": "Can schools adapt it?", "id": "Bagaimana sekolah menyesuaikannya?", "entities": []},
        {"en": "Is leave paid?", "id": "Apakah cuti dibayar?", "entities": []},
    ]
    assert await suggest.well_asked(questions, UsageTracker()) == questions[:1]
    assert asked[0]["state"]["indonesian_2"] == "Bagaimana sekolah menyesuaikannya?"
    assert await suggest.well_asked([], UsageTracker()) == [] and len(asked) == 1


async def test_questions_to_ask_next_follow_the_readers_setting_not_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picked = AsyncMock(return_value=["Siapa yang menyetujui cuti?"])
    monkeypatch.setattr(stream, "next_questions", picked)

    class Asked:
        def __aiter__(self) -> AsyncIterator[dict]:
            return self

        async def __anext__(self) -> dict:
            raise StopAsyncIteration

        close = AsyncMock()

    monkeypatch.setattr(stream, "messages", SimpleNamespace(find=lambda *a, **k: Asked()))
    room = {"_id": ObjectId()}
    run = stream.AnswerRun(room, {"_id": ObjectId(), "suggestion_language": "id"}, "Q", None)
    run.status, run.language = "completed", "en"
    assert await run.next_questions([{"document_id": "d"}]) == ["Siapa yang menyetujui cuti?"]
    assert picked.await_args.args[2] == "id"
