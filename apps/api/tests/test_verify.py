import pytest

from knowledge_assistant.decisions import ChoiceAnswer, DecisionResult, NoulAnswer, Usage
from knowledge_assistant.indexing import verify
from knowledge_assistant.indexing.verify import (
    STRENGTHS,
    Check,
    Request,
    _parts,
    confirm_entities,
    confirm_pronouns,
    confirm_statements,
    evidence,
    statement_check,
    verdict,
)
from knowledge_assistant.usage.tracker import UsageTracker

NAMES = {"Employer": ["employers", "the employer", "you"]}
PASSAGES = [
    {"section": "Duties", "text": "Employers and staff must keep a record. Report hazards."},
    {"section": "Records", "text": "Records are kept on site. Visitors may park."},
]


def answer(choice: str, top: float) -> ChoiceAnswer:
    rest = (1 - top) / (len(STRENGTHS) - 1)
    probabilities = {name: top if name == choice else rest for name in STRENGTHS}
    share = 1 / len(STRENGTHS)
    return ChoiceAnswer(
        type="choice",
        choice=choice,
        probabilities=probabilities,
        confidence=(top - share) / (1 - share),
    )


def yes(chance: float) -> NoulAnswer:
    return NoulAnswer(type="noul", noul=chance)


def rule(text: str, passage: int, **fields: object) -> dict:
    return {"kind": "rule", "text": text, "passage": passage, **fields}


@pytest.mark.parametrize(
    ("question", "chance", "expected"),
    [
        ("said", 0.7, True),
        ("said", 0.69, None),
        ("said", 0.31, None),
        ("said", 0.3, False),
        ("same_entity", 0.9, None),
        ("same_entity", 0.95, True),
    ],
)
def test_a_judged_yes_no_answer_is_yes_no_or_uncertain_by_its_question(
    question: str, chance: float, expected: bool | None
) -> None:
    assert verdict(yes(chance), question) is expected


def test_a_rule_asks_whether_its_passage_says_it_its_strength_and_who_does_it() -> None:
    check = statement_check(
        rule("Employers and staff must act.", 0, actors=["Employer", "Staff"]), NAMES, "Employer"
    )
    assert set(check.questions) == {
        "said",
        "omits",
        "has_strength",
        "strength",
        "has_claim",
        "claim",
        "named_a1",
        "named_a2",
        "reader",
    }
    assert set(check.questions["claim"]["criteria"]) == set(STRENGTHS) >= {"need not"}
    assert check.entry["actors"] == {
        "a1": {"name": "Employer", "names": NAMES["Employer"]},
        "a2": {"name": "Staff", "names": ["Staff"]},
    }
    assert "`{item}.actors.a2`" in check.questions["named_a2"]["instructions"]
    assert (
        "reader"
        not in statement_check(rule("Staff act.", 0, actors=["Staff"]), NAMES, "Employer").questions
    )
    fact = {"kind": "fact", "text": "Records exist.", "passage": 0}
    assert set(statement_check(fact, NAMES, "Employer").questions) == {"said", "omits"}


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


async def test_each_passage_is_asked_alone_with_only_its_statements(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = []

    async def fake(payload: dict, config: dict) -> DecisionResult:
        sent.append(payload)
        answers = {
            name: answer("must", 0.9)
            if question["type"] == "choice"
            else yes(0.1 if name.endswith("_omits") else 0.9)
            for name, question in payload["questions"].items()
        }
        return DecisionResult(
            model="jev", answers=answers, usage=Usage(input_tokens=1, output_tokens=0)
        )

    monkeypatch.setattr(verify.decide, "ainvoke", fake)
    statements = [
        rule("Employers and staff must keep a record.", 0, actors=["Employer"]),
        rule("Visitors may park.", 1),
        rule("Staff report hazards.", 0),
    ]
    kept, rejected, log = await confirm_statements(
        statements,
        PASSAGES,
        [{"pronoun": "you", "refers_to": "employers"}],
        NAMES,
        None,
        UsageTracker(),
    )
    assert [payload["state"]["passage"]["text"] for payload in sent] == [
        p["text"] for p in PASSAGES
    ]
    assert [list(payload["state"]["statements"]) for payload in sent] == [["s1", "s2"], ["s1"]]
    assert sent[0]["state"]["statements"]["s2"]["text"] == "Staff report hazards."
    assert sent[0]["state"]["pronouns"] == [{"pronoun": "you", "refers_to": "employers"}]
    said = sent[0]["questions"]["s2_said"]["instructions"]
    assert "`statements.s2.text`" in said and "`passage.text`" in said and "{" not in said
    assert {payload["model"] for payload in sent} == {"verify"}
    assert [item["modality"] for item in kept] == ["must", "must", "must"] and not rejected


async def test_statements_settle_their_strength_and_actors_and_every_judgment_is_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def judge(said: float, source: tuple = ("must", 0.9, 0.9), **extra: object) -> dict:
        """A rule's answers: faithfulness, the passage's strength and a matching claim."""
        strength, top, has = source
        return {
            "said": yes(said),
            "omits": yes(0.1),
            "has_strength": yes(has),
            "strength": answer(strength, top),
            "has_claim": yes(0.9),
            "claim": answer(strength, 0.9),
            **extra,
        }

    async def judged(requests: list[Request], tracker: UsageTracker) -> list[list[dict]]:
        return [
            [
                judge(0.95, named_a1=yes(0.2), named_a2=yes(0.5), reader=yes(0.9)),
                judge(0.1),
                judge(0.9, omits=yes(0.8)),
            ],
            [
                {"said": yes(0.5), "omits": yes(0.1)},
                judge(0.9, ("may", 0.6, 0.8)),
                judge(0.9, ("must", 0.9, 0.1)),
                judge(0.9, ("should", 0.9, 0.9), claim=answer("must", 0.9)),
            ],
        ]

    monkeypatch.setattr(verify, "ask", judged)
    statements = [
        rule("Employers and staff must keep a record.", 0, actors=["Employer", "Staff"]),
        rule("Employers must report hazards.", 0),
        rule("Employers must report hazards weekly.", 0),
        {"kind": "fact", "text": "Records are kept on site.", "passage": 1},
        rule("Visitors may park.", 1),
        rule("Staff record visits.", 1),
        rule("Staff must sign the register.", 1),
    ]
    kept, rejected, log = await confirm_statements(
        statements, PASSAGES, [], NAMES, "Employer", UsageTracker()
    )
    assert [(k["text"], k["modality"], k.get("actors")) for k in kept] == [
        ("Employers and staff must keep a record.", "must", ["Employer"]),
        ("Visitors may park.", None, None),
        ("Staff record visits.", None, None),
    ]
    assert rejected == {
        "actor_uncertain": 1,
        "not_said": 1,
        "condition_dropped": 1,
        "said_uncertain": 1,
        "strength_not_in_source": 1,
    }
    outcomes = [(entry["check"], entry["outcome"]) for entry in log]
    assert ("strength", "uncertain") in outcomes and ("strength", "no strength") in outcomes
    assert outcomes.count(("actor", "kept")) == 1 and len(outcomes) == 15


def test_a_need_not_strength_is_one_of_the_options() -> None:
    assert list(STRENGTHS)[-1] == "need not" and len(STRENGTHS) == 6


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
    assert await confirm_statements([], [], [], {}, None, tracker) == ([], {}, [])
    assert await confirm_entities([], "", set(), tracker) == ([], {}, [])
    assert await confirm_pronouns([], "", tracker) == ([], {}, [])
