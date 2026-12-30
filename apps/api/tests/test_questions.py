import json
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from botocore.exceptions import ClientError
from bson import ObjectId
from pydantic import ValidationError
from table_specs import read, role, sheet, table

from knowledge_assistant import decisions
from knowledge_assistant.chat import stream
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.llm import Refused
from knowledge_assistant.clients.mock_llm import respond
from knowledge_assistant.decisions import NoulAnswer
from knowledge_assistant.indexing import suggest
from knowledge_assistant.indexing.suggest import Suggestion, Suggestions, checked
from knowledge_assistant.lineage import acting
from knowledge_assistant.spaces import questions
from knowledge_assistant.spaces.questions import rank_next, round_robin
from knowledge_assistant.tables import queries
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.tables.structure import Mark, RowRole
from knowledge_assistant.usage.tracker import UsageTracker
from knowledge_assistant.users import router as users_router


@pytest.fixture(autouse=True)
def run() -> Iterator[None]:
    """Each test runs in one indexing run, whose activity every kept answer names."""
    with acting("suggest-run"):
        yield


def _fact(subject: str = "ent_a", object_: str | None = None) -> dict:
    return {"statement": "A fact.", "subject": subject, "object": object_}


async def test_the_writer_reads_every_fact_of_the_document(monkeypatch: pytest.MonkeyPatch) -> None:
    model = SimpleNamespace(
        ainvoke=AsyncMock(return_value=Suggestions(language="en", questions=[]))
    )
    built = SimpleNamespace(with_structured_output=lambda *_, **__: model)
    monkeypatch.setattr(suggest, "chat_model", lambda *_: built)
    monkeypatch.setattr(suggest, "well_asked", AsyncMock(side_effect=lambda kept, _: kept))
    facts = [{"statement": f"Fact {n}.", "subject": "ent_a", "object": None} for n in range(1265)]
    await suggest.suggest("Guide", facts, {}, UsageTracker())
    [(_, system), (_, request)] = model.ainvoke.await_args.args[0]
    assert len(json.loads(request)["facts"]) == 1265 and "up to 8 questions" in system


async def test_refused_suggestions_are_handed_back_with_their_faults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stray = Suggestions(language="en", questions=[_ask("Who pays?", "Siapa membayar?", [9])])
    right = Suggestions(language="en", questions=[_ask("Who pays?", "Siapa membayar?", [1])])
    model = SimpleNamespace(ainvoke=AsyncMock(side_effect=[stray, right]))
    built = SimpleNamespace(with_structured_output=lambda *_, **__: model)
    monkeypatch.setattr(suggest, "chat_model", lambda *_: built)
    monkeypatch.setattr(suggest, "well_asked", AsyncMock(side_effect=lambda kept, _: kept))
    found = await suggest.suggest("Guide", [_fact()], {}, UsageTracker())
    assert [question["en"] for question in found["questions"]] == ["Who pays?"]
    (_, _), (_, _), (_, refused), (_, told) = model.ainvoke.await_args.args[0]
    assert json.loads(refused)["questions"][0]["facts"] == [9]
    assert "cites a fact the document doesn't hold. Who pays?" in told


def _ask(en: str, id_: str, facts: list[int], sql: str = "") -> Suggestion:
    return Suggestion(en=en, id=id_, facts=facts, sql=sql)


def test_questions_rest_on_real_facts_in_both_languages_without_repeats() -> None:
    facts = [_fact("ent_role", "ent_claim"), _fact("ent_claim")]
    suggestions = Suggestions(
        language="en",
        questions=[
            _ask("Who approves a claim?", "Siapa yang menyetujui klaim?", [1]),
            _ask("Who approves a claim?", "Siapa menyetujui klaim?", [1]),
            _ask("When is a claim due?", "Kapan batas klaim?", [2, 1]),
            # The model writes plain text from plain facts, so a sign stays as it is written.
            _ask("Is ALT  <ULN normal?", "Apakah ALT <ULN normal?", [1]),
        ],
    )

    kept = checked(suggestions, facts)

    asked = ["Who approves a claim?", "When is a claim due?", "Is ALT <ULN normal?"]
    assert [q["en"] for q in kept] == asked
    assert kept[2]["id"] == "Apakah ALT <ULN normal?"
    assert kept[0]["entities"] == ["ent_claim", "ent_role"]


@pytest.mark.parametrize(
    ("questions", "told"),
    [
        ([_ask("When is it due?", "Kapan batasnya?", [9])], "cites a fact the document"),
        ([_ask("When is it due?", "Kapan batasnya?", [])], "rests on no fact and no query"),
        ([_ask(f"Q{n}?", f"Q{n}?", [1]) for n in range(9)], "suggested 9 questions"),
    ],
)
def test_a_suggestion_that_rests_on_nothing_or_overruns_is_refused(
    questions: list[Suggestion], told: str
) -> None:
    with pytest.raises(Refused, match=told):
        checked(Suggestions(language="en", questions=questions), [_fact()])


async def test_mock_mode_writes_a_document_its_question(monkeypatch: pytest.MonkeyPatch) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for module in (llm, decisions):
            monkeypatch.setattr(module, "http_client", lambda _: client)
        with acting("suggest-run"):
            found = await suggest.suggest("Claims", [_fact()], {}, UsageTracker())
    assert [q["en"] for q in found["questions"]] == [
        "By when must a reimbursement claim be submitted?"
    ]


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

    async def history() -> AsyncIterator[str]:
        for _ in range(10_000):
            yield "Unrelated old question"
        yield "WHO APPROVES!!!"
        yield "Kapan batasnya..."
        raise AssertionError("History was consumed after every candidate was excluded")

    assert (
        await questions.next_questions(
            [{"document_id": str(document_id), "chunk_id": "chunk"}], set(), history(), "en"
        )
        == []
    )


@pytest.fixture
def injuries(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[dict, dict]]:
    """A workbook of one table, a missing value and a total among its rows."""
    cells: list[list] = [["Industry", "Deaths"], ["All", 9], ["Farming", 2], ["Mining", 7]]
    cells += [["Fishing", "[x]"]]
    columns = [role("A", "category", "Industry"), role("B", "count", "Deaths")]
    total = RowRole(role="total", level=0, rows=[2], column="", text="")
    hidden = Mark(letter="B", mark="[x]", note="Suppressed.")
    [found] = read(sheet(cells), table("A1:B5", columns, rows=[total], marks=[hidden]))
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([found])))
    return {"a1": ({"_id": "d", "filename": "a.xlsx"}, card(0, found))}


GOOD = {
    "How many died in farming?": "deaths_b FROM a1 WHERE industry_a = 'Farming'",
    "Which industry had the most deaths?": "industry_a, deaths_b FROM a1 "
    "WHERE row_kind = 'data' ORDER BY deaths_b DESC NULLS LAST LIMIT 1",
}
BAD = {
    "How many died in forestry?": "deaths_b FROM a1 WHERE industry_a = 'Forestry'",
    "How many died in fishing?": "industry_a, deaths_b FROM a1 WHERE industry_a = 'Fishing'",
    "How many died altogether?": "sum(deaths_b) FROM a1",
    "How many were hurt in mining?": "hurt FROM a1 WHERE industry_a = 'Mining'",
    "What is one?": "1",
}


def _suggesting(monkeypatch: pytest.MonkeyPatch, queried: dict[str, str]) -> SimpleNamespace:
    asked = [_ask(en, en, [], f"SELECT {sql}") for en, sql in queried.items()]
    asked.append(_ask("Who reports a death?", "Siapa yang melapor?", [1]))
    model = SimpleNamespace(
        ainvoke=AsyncMock(return_value=Suggestions(language="en", questions=asked))
    )
    built = SimpleNamespace(with_structured_output=lambda *_, **__: model)
    monkeypatch.setattr(suggest, "chat_model", lambda *_: built)
    monkeypatch.setattr(suggest, "well_asked", AsyncMock(side_effect=lambda kept, _: kept))
    return model


async def test_a_question_on_a_table_is_kept_when_its_query_reads_an_answer(
    monkeypatch: pytest.MonkeyPatch, injuries: dict[str, tuple[dict, dict]]
) -> None:
    model = _suggesting(monkeypatch, GOOD)
    found = await suggest.suggest("Injuries", [_fact()], injuries, UsageTracker())
    assert [question["en"] for question in found["questions"]] == [*GOOD, "Who reports a death?"]
    assert all(question.keys() == {"en", "id", "entities"} for question in found["questions"])
    [(_, system), (_, request)] = model.ainvoke.await_args.args[0]
    assert "up to 8 questions" in system and suggest.TABLE_QUESTIONS in system
    assert json.loads(request)["tables"][0]["alias"] == "a1"


@pytest.mark.parametrize("question", BAD)
async def test_a_question_whose_query_reads_no_answer_refuses_the_suggestions(
    monkeypatch: pytest.MonkeyPatch, injuries: dict[str, tuple[dict, dict]], question: str
) -> None:
    _suggesting(monkeypatch, GOOD | {question: BAD[question]})
    with pytest.raises(Refused, match="A suggested question's query"):
        await suggest.suggest("Injuries", [_fact()], injuries, UsageTracker())


async def test_a_workbook_without_facts_still_gets_questions_from_what_is_stored_of_it(
    monkeypatch: pytest.MonkeyPatch, injuries: dict[str, tuple[dict, dict]]
) -> None:
    [(_, stored)] = injuries.values()
    saved = AsyncMock()
    record = {"_id": "d", "filename": "a.xlsx", "tables": [stored]}
    collection = SimpleNamespace(find_one=AsyncMock(return_value=record), update_one=saved)
    monkeypatch.setattr(suggest, "documents", collection)
    written = AsyncMock(return_value={"language": "en", "questions": []})
    monkeypatch.setattr(suggest, "suggest", written)

    with acting("suggest-run"):
        await suggest.write_questions(ObjectId(), [], UsageTracker())

    title, _, offered, _ = written.await_args.args
    assert saved.await_args.args[1]["$set"]["questions_activity"] == "suggest-run"
    assert title == "a"
    assert offered == {"a1": (record, stored)}
    saved.assert_awaited_once()

    collection.find_one.return_value = None
    with acting("suggest-run"):
        await suggest.write_questions(ObjectId(), [_fact()], UsageTracker())
    assert written.await_count == saved.await_count == 1, "a deleted document costs no call"


async def test_a_storage_failure_leaves_the_questions_to_be_written_later(
    monkeypatch: pytest.MonkeyPatch, injuries: dict[str, tuple[dict, dict]]
) -> None:
    failed = ClientError({"Error": {"Code": "503"}}, "GetObject")
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(side_effect=failed))
    with pytest.raises(ClientError):
        await suggest.query_answers("SELECT deaths_b FROM a1", queries.TableSession(injuries))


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


async def test_a_question_whose_languages_differ_or_that_asks_no_information_is_left_out(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:

    asked: list[dict] = []
    # Pair 1 is alike and open, pair 2 asks two different things, and pair 3 is yes or no.
    chances = {"alike_1": 0.84, "open_1": 0.93, "alike_2": 0.66, "open_2": 0.93}
    chances |= {"alike_3": 0.96, "open_3": 0.56}

    async def decide(payload: dict, config: dict) -> SimpleNamespace:
        asked.append(payload)
        answers = {
            name: NoulAnswer(type="noul", noul=chances[name]) for name in payload["questions"]
        }
        return SimpleNamespace(answer="answer", answers=answers)

    monkeypatch.setattr(suggest, "decide", SimpleNamespace(ainvoke=decide))
    questions = [
        {"en": "Who approves leave?", "id": "Siapa yang menyetujui cuti?", "entities": []},
        {"en": "Can schools adapt it?", "id": "Bagaimana sekolah menyesuaikannya?", "entities": []},
        {"en": "Is leave paid?", "id": "Apakah cuti dibayar?", "entities": []},
    ]
    with acting("suggest-run"):
        assert await suggest.well_asked(questions, UsageTracker()) == questions[:1]
        assert await suggest.well_asked([], UsageTracker()) == [] and len(asked) == 1
    assert asked[0]["state"]["indonesian_2"] == "Bagaimana sekolah menyesuaikannya?"
    # A question left out is named by its words, as nothing else keeps it.
    made = list(lineage_records["decisions"].rows.values())
    assert [d["outcome"] for d in made] == [True, False, False]
    assert made[1]["subject"]["question"]["en"] == "Can schools adapt it?"
    assert made[1]["value"] == {"alike": 0.66, "open": 0.93}
    assert [ref["question"] for ref in made[1]["rests_on"]] == ["alike_2", "open_2"]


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
    found = await run.next_questions([{"document_id": "d"}], set())
    assert found == ["Siapa yang menyetujui cuti?"]
    assert picked.await_args.args[3] == "id"
