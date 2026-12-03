import json
from pathlib import Path

import pytest

from knowledge_assistant.clients.mock_llm import RESPONSES
from knowledge_assistant.decisions import NoulAnswer
from knowledge_assistant.indexing import verify
from knowledge_assistant.indexing.profile import (
    INPUT_CHARS,
    Actor,
    Profile,
    checked,
    outline,
    profile,
    request,
)
from knowledge_assistant.indexing.structure import bodies, document_passages
from knowledge_assistant.usage.tracker import UsageTracker

SAMPLES = json.loads((Path(__file__).parent / "data/ocr_samples.json").read_text(encoding="utf-8"))
ABSENCE = SAMPLES["Pupil absence pp. 4-6"]
PAGES = [
    (
        "# Health and safety\nYou, the employer, must report injuries. Employers keep records.\n"
        "We, HSE, inspect workplaces. Inspectors visit 3 times a year."
    )
]


def draft(**fields: object) -> Profile:
    base = {
        "kind": "guidance",
        "pronouns": [{"pronoun": "you", "refers_to": "the employer"}],
        "actors": [],
        "reader": "",
        "applies_to": "Employers",
        "jurisdiction": "",
        "edition": "",
        "summary": "A guide to reporting injuries.",
    }
    return Profile.model_validate({**base, **fields})


def test_the_outline_lists_each_heading_once_by_depth_with_its_page() -> None:
    found, _ = document_passages(bodies(ABSENCE))
    lines = outline(found).splitlines()
    assert len(lines) == len(set(lines))
    assert lines[0].endswith("(p. 1)") and not lines[0].startswith(" ")
    assert any(line.startswith("  ") for line in lines)


def test_the_request_shares_its_budget_between_the_outline_and_every_page() -> None:
    pages = ["word " * 3000] * 40
    found, _ = document_passages(pages)
    sent = json.loads(request("guide.pdf", pages, found))
    assert [page["page"] for page in sent["pages"]] == list(range(1, 41))
    assert len(sent["outline"]) + sum(len(page["text"]) for page in sent["pages"]) <= INPUT_CHARS


def test_names_absent_from_the_text_are_dropped_and_present_ones_kept() -> None:
    actors = [
        Actor(name="Employer", type="role", names=["the employer", "Employers", "you", "bosses"]),
        Actor(name="Regulator", type="organisation", names=["the regulator"]),
    ]
    result, rejected = checked(draft(actors=actors), "guide.pdf", PAGES)
    assert [(a.name, a.names) for a in result.actors] == [
        ("Employer", ["the employer", "Employers", "you"])
    ]
    assert rejected == {"dropped_name": 2, "dropped_actor": 1}


def test_a_listed_pronoun_and_every_name_the_text_uses_pass_the_code_check() -> None:
    actors = [Actor(name="HSE", type="organisation", names=["HSE", "we", "inspectors"])]
    stated = [{"pronoun": "we", "refers_to": "HSE"}]
    result, _ = checked(draft(pronouns=stated, actors=actors), "guide.pdf", PAGES)
    assert result.actors[0].names == ["HSE", "we", "inspectors"]


def test_an_actor_named_only_by_a_pronoun_is_dropped() -> None:
    actors = [Actor(name="Reader", type="role", names=["you"])]
    result, rejected = checked(draft(actors=actors), "guide.pdf", PAGES)
    assert result.actors == [] and rejected["dropped_actor"] == 1


def judge(asked: list, refused: set[str]) -> object:
    """A judge that confirms every name and pronoun link except the refused ones."""

    async def judged(requests: list, tracker: UsageTracker) -> list[list[dict]]:
        answers = []
        for sent in requests:
            found = []
            for check in sent.checks:
                value = check.entry.get("name") or check.entry.get("pronoun")
                asked.append(value)
                chance = 0.1 if value in refused else 0.95
                found.append(
                    {name: NoulAnswer(type="noul", noul=chance) for name in check.questions}
                )
            answers.append(found)
        return answers

    return judged


async def test_the_judge_decides_each_alias_that_is_not_a_form_of_the_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = "Appoint someone as the appointed person. The regulator, HSE, inspects sites."
    actors = [
        {"name": "Appointed person", "type": "role", "names": ["appointed person", "someone"]},
        {
            "name": "Health and Safety Executive",
            "type": "organisation",
            "names": ["HSE", "The regulator"],
        },
    ]
    described = {**RESPONSES["describe"], "actors": actors}
    monkeypatch.setitem(RESPONSES, "describe", described)
    asked: list = []
    monkeypatch.setattr(verify, "ask", judge(asked, {"someone"}))
    found, _ = document_passages([page])
    result, rejected, log = await profile("guide.pdf", [page], found, UsageTracker())
    assert asked == ["someone", "HSE", "The regulator"]
    assert [a.names for a in result.actors] == [["appointed person"], ["HSE", "The regulator"]]
    assert rejected["name_not_same_entity"] == 1 and len(log) == 3


async def test_a_refused_pronoun_link_no_longer_counts_as_an_actor_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = "You must submit claims. Employees submit reimbursement claims within 30 days."
    described = {
        **RESPONSES["describe"],
        "pronouns": [{"pronoun": "you", "refers_to": "Employees"}],
        "actors": [{"name": "Employee", "type": "role", "names": ["employees", "you"]}],
    }
    monkeypatch.setitem(RESPONSES, "describe", described)
    asked: list = []
    monkeypatch.setattr(verify, "ask", judge(asked, {"you"}))
    found, _ = document_passages([page])
    result, rejected, _ = await profile("claims.pdf", [page], found, UsageTracker())
    assert asked == ["you", "you"] and result.pronouns == []
    assert result.actors[0].names == ["employees"]
    assert rejected == {"pronoun_not_confirmed": 1, "name_not_same_entity": 1}


async def test_the_reader_is_kept_only_when_it_names_a_kept_actor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = ["Employees submit reimbursement claims within 30 days."]
    found, _ = document_passages(pages)
    for reader, kept in (("Employee", "Employee"), ("Manager", "")):
        monkeypatch.setitem(RESPONSES, "describe", {**RESPONSES["describe"], "reader": reader})
        result, rejected, _ = await profile("claims.pdf", pages, found, UsageTracker())
        assert result.reader == kept and rejected.get("unknown_reader", 0) == (not kept)


def test_a_pronoun_whose_party_is_absent_and_unstated_numbers_are_cleared() -> None:
    result, rejected = checked(
        draft(
            pronouns=[{"pronoun": "you", "refers_to": "landlords"}],
            summary="Inspectors visit 4 times a year.",
            edition="2024",
        ),
        "guide.pdf",
        PAGES,
    )
    assert (result.pronouns, result.summary, result.edition) == ([], "", "")
    assert rejected == {"absent_pronoun": 1, "number_summary": 1, "number_edition": 1}


def test_a_pronoun_of_any_language_names_its_actor_once_the_profile_states_it() -> None:
    page = "Anda wajib melapor. Pegawai menyimpan catatan."
    actors = [Actor(name="Pegawai", type="role", names=["Pegawai", "Anda"])]
    stated = draft(pronouns=[{"pronoun": "Anda", "refers_to": "Pegawai"}], actors=actors)
    assert checked(stated, "panduan.pdf", [page])[0].actors[0].names == ["Pegawai", "Anda"]


def test_a_summary_with_only_stated_numbers_is_kept() -> None:
    kept, _ = checked(draft(summary="Inspectors visit 3 times a year."), "guide.pdf", PAGES)
    assert kept.summary == "Inspectors visit 3 times a year."


async def test_the_profile_call_returns_the_checked_profile() -> None:
    pages = ["Employees submit reimbursement claims within 30 days."]
    found, _ = document_passages(pages)
    result, rejected, log = await profile("claims.pdf", pages, found, UsageTracker())
    assert result.actors[0].names == ["employees"] and not rejected and log == []


def test_a_singular_name_for_an_ies_plural_is_kept() -> None:
    page = "Governing bodies approve the policy."
    actors = [Actor(name="Governing body", type="role", names=["Governing bodies"])]
    assert (
        checked(draft(pronouns=[], actors=actors), "guide.pdf", [page])[0].actors[0].name
        == "Governing body"
    )


def test_the_filename_counts_as_text_the_profile_may_state() -> None:
    result, rejected = checked(draft(edition="March 2018"), "Guide - March 2018.pdf", PAGES)
    assert result.edition == "March 2018" and not rejected


def test_a_jurisdiction_the_text_never_names_is_cleared() -> None:
    result, rejected = checked(draft(jurisdiction="Great Britain"), "guide.pdf", PAGES)
    assert result.jurisdiction == "" and rejected == {"absent_jurisdiction": 1}
    named = ["Employers in Great Britain must report injuries."]
    assert checked(draft(jurisdiction="Great Britain"), "guide.pdf", named)[0].jurisdiction
