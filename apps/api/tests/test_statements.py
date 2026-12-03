import pytest

from knowledge_assistant.clients.mock_llm import OCR, STATEMENT
from knowledge_assistant.indexing.profile import Actor, Profile, Pronoun
from knowledge_assistant.indexing.statements import (
    EXTRACT_CHARS,
    Statements,
    actor_names,
    batches,
    check,
    extract,
)
from knowledge_assistant.indexing.structure import document_passages
from knowledge_assistant.usage.tracker import UsageTracker

PROFILE = Profile(
    kind="guidance",
    pronouns=[Pronoun(pronoun="you", refers_to="employers")],
    actors=[
        Actor(name="Employer", type="role", names=["employers", "you"]),
        Actor(name="Training provider", type="organisation", names=["training providers"]),
        Actor(name="Parent", type="role", names=["parents"]),
        Actor(name="School", type="organisation", names=["schools"]),
    ],
    reader="Employer",
    applies_to="Workplaces",
    jurisdiction="",
    edition="",
    summary="",
)
TABLE = "| Year | Rate |\n|---|---|\n| 2017/18 | 4.2% |\n| 2018/19 | 4.2% |\n| 2019/20 | 3.9% |"


def passage(text: str, **fields: object) -> dict:
    found = {
        "text": text,
        "path": ["Section"],
        "section": "Section",
        "page_start": 1,
        "page_offsets": [[0, 1]],
    }
    return {**found, **fields}


def statement(quote: str, text: str, record: dict, number: int = 0) -> dict:
    return {"passage": number, "quote": quote, "record": record, "text": text}


def rule(**fields: object) -> dict:
    base = {
        "kind": "rule",
        "actors": [],
        "action": "act",
        "object": None,
        "condition": None,
        "exception": None,
        "deadline": None,
        "limit": None,
        "applies_to": None,
    }
    return {**base, **fields}


def measure(value: str, period: str | None = None) -> dict:
    return {
        "kind": "measure",
        "measure": "Rate",
        "value": value,
        "unit": None,
        "period": period,
        "breakdown": None,
    }


def checked(passages: list[dict], *items: dict, entities: tuple = ()) -> tuple[list[dict], dict]:
    found = Statements.model_validate({"entities": list(entities), "statements": list(items)})
    kept, _, rejected = check(found, passages, list(range(len(passages))), PROFILE)
    return kept, dict(rejected)


def test_batches_stay_in_one_top_section_and_a_cut_run_reads_the_passage_before() -> None:
    long = "word " * (EXTRACT_CHARS // 10)
    found = [
        passage(long, path=["A"]),
        passage(long, path=["A"]),
        passage(long, path=["A"]),
        passage("short", path=["B"]),
    ]
    runs = batches(found)
    assert [run for _, run in runs] == [[0, 1], [2], [3]]
    assert [context is found[1] for context, _ in runs] == [False, True, False]


def test_a_confirmed_rule_keeps_its_fields_page_and_joint_actors() -> None:
    text = "Parents and schools should agree a plan.\n\nOther text."
    record = rule(actors=["Parent", "School"], action="agree a plan")
    kept, rejected = checked(
        [passage(text, page_offsets=[[0, 3], [42, 4]], page_start=3)],
        statement(
            "Parents and schools should agree a plan.",
            "Parents and schools should agree a plan.",
            record,
        ),
    )
    assert rejected == {}
    assert kept[0]["actors"] == ["Parent", "School"] and kept[0]["page"] == 3


@pytest.mark.parametrize(
    ("text", "item", "reason"),
    [
        (
            "Employers keep records.",
            statement("Employers file records.", "x", rule()),
            "quote_not_in_passage",
        ),
        (
            "Employers keep records for 3 years.",
            statement("keep records", "Employers keep records for 5 years.", rule()),
            "number_not_in_passage",
        ),
    ],
)
def test_a_statement_its_passage_does_not_confirm_is_rejected(
    text: str, item: dict, reason: str
) -> None:
    kept, rejected = checked([passage(text)], item)
    assert kept == [] and rejected == {reason: 1}


def test_every_number_must_occur_in_the_passage_and_the_judge_decides_which_row() -> None:
    text = "Rates fell from 4.2% in 2017/18.\n\n" + TABLE
    same_row = statement("3.9%", "The rate was 3.9% in 2019/20.", measure("3.9%", "2019/20"))
    other_row = statement("3.9%", "The rate was 3.9% in 2017/18.", measure("3.9%", "2017/18"))
    absent = statement("4.2%", "The rate was 4.4% in 2018/19.", measure("4.4%", "2018/19"))
    kept, rejected = checked([passage(text)], same_row, other_row, absent)
    assert [s["text"] for s in kept] == [
        "The rate was 3.9% in 2019/20.",
        "The rate was 3.9% in 2017/18.",
    ]
    assert rejected == {"number_not_in_passage": 1}


def test_an_incomplete_record_is_kept_as_a_fact() -> None:
    text = "Employers must keep a record of every incident."
    kept, rejected = checked(
        [passage(text)],
        statement(text, text, rule()),
        statement(text, "Incidents are recorded.", rule(action="")),
    )
    assert [item["kind"] for item in kept] == ["rule", "fact"] and rejected == {
        "incomplete_rule": 1
    }


def test_a_statement_outside_the_run_or_repeated_is_not_kept() -> None:
    text = "Keep a record."
    item = statement(text, "Keep a record.", rule())
    kept, rejected = checked([passage(text)], item, item, {**item, "passage": 5})
    assert len(kept) == 1 and rejected == {"duplicate": 1, "unknown_passage": 1}


async def test_extraction_returns_the_confirmed_statements_of_every_batch() -> None:
    _, found = document_passages([OCR])

    async def progress(_: int) -> None:
        return None

    result = await extract(PROFILE, found, UsageTracker(), progress)
    assert [s["text"] for s in result.statements] == [STATEMENT] and not result.rejected
    assert result.statements[0]["deadline"] == "within 30 days of the expense date"
    # The mock judge finds that the passage states the rule and gives it no strength.
    assert result.statements[0]["modality"] is None
    assert [entry["outcome"] for entry in result.decisions] == ["kept", "no strength"]
    assert result.entities == [
        {
            "name": "Reimbursement claim",
            "type": "process",
            "names": ["Reimbursement claims"],
            "holds": None,
        }
    ]


def test_entity_names_the_run_does_not_use_are_dropped() -> None:
    text = "Ann Lee, the office manager, keeps the Accident Book (BI 510)."
    entities = [
        {
            "name": "Ann Lee",
            "type": "person",
            "names": ["Ann Lee", "she"],
            "holds": "Office manager",
        },
        {"name": "Office manager", "type": "role", "names": ["office manager"], "holds": None},
        {
            "name": "Accident book",
            "type": "form",
            "names": ["Accident Book", "BI 510"],
            "holds": None,
        },
        {"name": "Fire log", "type": "form", "names": ["fire log"], "holds": None},
    ]
    found = Statements.model_validate({"entities": entities, "statements": []})
    _, kept, rejected = check(found, [passage(text)], [0], PROFILE)
    assert [(e["name"], e["names"]) for e in kept] == [
        ("Ann Lee", ["Ann Lee"]),
        ("Office manager", ["office manager"]),
        ("Accident book", ["Accident Book", "BI 510"]),
    ]
    assert kept[0]["holds"] == "Office manager"
    assert rejected == {"dropped_name": 2, "dropped_entity": 1}


def test_actor_names_join_the_profile_forms_and_the_extracted_names() -> None:
    entities = [
        {"name": "Employer", "names": ["the employer", "employers"]},
        {"name": "HSE", "names": ["HSE"]},
    ]
    names = actor_names(PROFILE, entities)
    assert names["Employer"] == ["employers", "you", "the employer"] and names["HSE"] == ["HSE"]
