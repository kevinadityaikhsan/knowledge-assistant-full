import pytest

from knowledge_assistant.decisions import DecisionResult, NoulAnswer, Usage
from knowledge_assistant.indexing import verify
from knowledge_assistant.indexing.verify import (
    Check,
    Request,
    _parts,
    confirm_entities,
    confirm_pronouns,
    evidence,
    verdict,
)
from knowledge_assistant.usage.tracker import UsageTracker


def yes(chance: float) -> NoulAnswer:
    return NoulAnswer(type="noul", noul=chance)


@pytest.mark.parametrize(
    ("question", "chance", "expected"),
    [
        ("same_name", 0.7, True),
        ("same_name", 0.69, None),
        ("same_name", 0.31, None),
        ("same_name", 0.3, False),
        ("same_entity", 0.9, None),
        ("same_entity", 0.95, True),
    ],
)
def test_a_judged_yes_no_answer_is_yes_no_or_uncertain_by_its_question(
    question: str, chance: float, expected: bool | None
) -> None:
    assert verdict(yes(chance), question) is expected


def test_evidence_is_the_text_around_the_first_use_or_the_first_use_near_another_word() -> None:
    text = "Intro. " + "x " * 200 + "The regulator, HSE, inspects sites. " + "y " * 200
    found = evidence(["the regulator"], text)
    assert found.startswith("x x") and "The regulator, HSE, inspects sites." in found
    assert len(found) <= 2 * verify.EVIDENCE_CHARS + len("The regulator")
    people = "John Daly signs. " + "z " * 200 + "John Daly (Manager) approves."
    assert "Manager" in evidence(["John Daly"], people, near="Manager")
    assert evidence(["absent"], text) == ""
    assert (
        evidence(["Employer", "employers"], "Rules. Employers report.")
        == "Rules. Employers report."
    )


def test_requests_split_only_at_the_question_limit() -> None:
    checks = [Check({}, {"a": {}, "b": {}}) for _ in range(160)]
    assert [len(part) for part in _parts(checks)] == [64, 64, 32]


async def test_a_request_holds_only_its_own_checks_and_each_question_names_its_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = []

    async def fake(payload: dict, config: dict) -> DecisionResult:
        sent.append(payload)
        answers = {name: yes(0.9) for name in payload["questions"]}
        return DecisionResult(
            model="jev", answers=answers, usage=Usage(input_tokens=1, output_tokens=0)
        )

    monkeypatch.setattr(verify.decide, "ainvoke", fake)
    question = {"refers": verify.noul("Is `{item}.name` used?", {})}
    requests = [
        Request(
            {"page": 1}, "names", [Check({"name": "a"}, question), Check({"name": "b"}, question)]
        ),
        Request({}, "names", [Check({"name": "c"}, question)]),
    ]
    answers = await verify.ask(requests, UsageTracker())
    assert [payload["state"] for payload in sent] == [
        {"page": 1, "names": {"n1": {"name": "a"}, "n2": {"name": "b"}}},
        {"names": {"n1": {"name": "c"}}},
    ]
    assert sent[0]["questions"]["n2_refers"]["instructions"] == "Is `names.n2.name` used?"
    assert {payload["model"] for payload in sent} == {"verify"}
    assert [len(found) for found in answers] == [2, 1]


async def test_names_and_held_roles_stay_only_when_the_judge_confirms_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = []

    async def judged(requests: list[Request], tracker: UsageTracker) -> list[list[dict]]:
        asked.extend(
            (request.key, [check.entry for check in request.checks]) for request in requests
        )
        return [
            [{"same_name": yes(0.97)}, {"same_name": yes(0.5)}],
            [{"holds": yes(0.1)}],
            [{"same_name": yes(0.1)}],
        ]

    monkeypatch.setattr(verify, "ask", judged)
    entities = [
        {
            "name": "Health and Safety Executive",
            "type": "organisation",
            "names": ["HSE", "the regulator", "Health and Safety Executive"],
        },
        {"name": "John Daly", "type": "person", "names": ["John Daly"], "holds": "Manager"},
        {"name": "First-aid kit", "type": "concept", "names": ["first-aid room"]},
    ]
    text = "The HSE, the regulator, visits. John Daly (Manager) signs."
    kept, rejected, log = await confirm_entities(entities, text, {"you"}, UsageTracker())
    assert [key for key, _ in asked] == ["names", "people", "names"]
    assert (
        asked[1][1][0]["role"] == "Manager" and "John Daly (Manager)" in asked[1][1][0]["evidence"]
    )
    assert [(e["name"], e["names"], e.get("holds")) for e in kept] == [
        ("Health and Safety Executive", ["HSE", "Health and Safety Executive"], None),
        ("John Daly", ["John Daly"], None),
    ]
    assert rejected == {"name_not_same_entity": 2, "role_not_held": 1, "dropped_entity": 1}
    assert [entry["outcome"] for entry in log] == ["kept", "uncertain", "removed", "removed"]


async def test_each_pronoun_link_is_asked_alone_and_stays_only_when_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = []

    async def judged(requests: list[Request], tracker: UsageTracker) -> list[list[dict]]:
        asked.extend(len(request.checks) for request in requests)
        return [[{"refers": yes(0.9)}], [{"refers": yes(0.5)}]]

    monkeypatch.setattr(verify, "ask", judged)
    pronouns = [
        {"pronoun": "you", "refers_to": "employers"},
        {"pronoun": "we", "refers_to": "HSE"},
    ]
    kept, rejected, log = await confirm_pronouns(
        pronouns, "You must act. We inspect.", UsageTracker()
    )
    assert asked == [1, 1] and kept == pronouns[:1] and rejected == {"pronoun_not_confirmed": 1}
    assert [entry["outcome"] for entry in log] == ["kept", "uncertain"]


async def test_nothing_to_judge_makes_no_request() -> None:
    tracker = UsageTracker()
    assert await confirm_entities([], "", set(), tracker) == ([], {}, [])
    assert await confirm_pronouns([], "", tracker) == ([], {}, [])
