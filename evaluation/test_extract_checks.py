"""Offline checks of how the extraction scorer reads an extraction against its case."""

import asyncio
import json
import re
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from check_extract import CASES, check_cases, misses, passages, read_as
from knowledge_assistant.indexing.extract import Extraction
from knowledge_assistant.indexing.pointing import fields, numbering, places
from knowledge_assistant.shared.html import printed

CASE = {
    "id": "case",
    "title": "Guide",
    "description": "Duties of employers.",
    "section": "Duties",
    "passage": "<p>Employers must assess risks to employees and contractors.</p>",
    "named": [["employer"], ["employee"], ["contractor"]],
    "never_named": ["guide"],
    "joined": ["employees and contractors"],
}


def said(text: str) -> list[dict]:
    """A one-paragraph passage's statements, the paragraph whole."""
    return [{"kind": "paragraph", "label": "", "text": text, "block": 0}]


SAID = said("Employers must assess risks to employees and contractors.")


def entity(name: str, kind: str = "group") -> dict:
    return {"name": name, "surface": name, "type": kind, "aliases": []}


def fact(subject: str, target: str) -> dict:
    return {
        "subject": subject,
        "force": "obligation",
        "action": "assesses risks to",
        "object": target,
        "value": None,
        "constraints": [],
        "statement": f"{subject} assesses risks to {target}.",
        "places": ["s1"],
    }


TEXT = "Employers must assess risks to employees and contractors."


def _words(case: dict, text: str) -> list[str]:
    """The words of the case's title, description, section and passage as the model reads them."""
    passage = passages(case if "pages" in case else case | {"passage": f"<p>{text}</p>"})[0]
    chunk = read_as(passage, said(text), 0)
    found = numbering(
        fields({"title": case["title"], "description": case["description"]}, chunk),
        places(chunk)[1],
    )
    return [found.units[key].text[slice(*found.units[key].tokens[n])] for key, n in found.at]


def _stretch(words: list[str], wanted: str) -> dict | None:
    """The numbered words that print the wanted words or begin them, each end named."""
    aim = "".join(printed(wanted).split()).casefold()
    for first in range(len(words)):
        held = ""
        for last in range(first, len(words)):
            held += words[last].casefold()
            if held == aim or (held.startswith(aim) and re.fullmatch(r"s?\W*", held[len(aim) :])):
                ends = {"first_word": words[first], "last_word": words[last]}
                return {"first": first, "last": last} | ends
            if not aim.startswith(held):
                break
    return None


def extraction(
    entities: list[dict], facts: list[dict], text: str = TEXT, case: dict = CASE
) -> Extraction:
    """The extraction as a model points into the case's numbered words, ids being names."""
    words = _words(case, text)
    gone = {"first": 10**6, "first_word": "-", "last": 10**6, "last_word": "-"}
    pointed = [
        {**e, "id": e["name"], "surface": _stretch(words, e["surface"]) or gone, "aliases": []}
        for e in entities
    ]
    stated = [
        f
        | {
            "value": [_stretch(words, f["value"]) or gone] if f["value"] else [],
            "constraints": [
                {"operator": c["operator"], "value": _stretch(words, c["value"]) or gone}
                for c in f["constraints"]
            ],
        }
        for f in facts
    ]
    return Extraction.model_validate({"entities": pointed, "facts": stated})


GOOD = extraction(
    [entity("Employer"), entity("Employee"), entity("Contractor")],
    [fact("Employer", "Employee"), fact("Employer", "Contractor")],
)


class Scorer(unittest.TestCase):
    def test_one_fact_per_listed_entity_misses_nothing(self) -> None:
        self.assertEqual(misses(CASE, [GOOD], [SAID]), [])

    def test_a_listed_entity_only_in_a_statement_is_not_linked(self) -> None:
        parties = [entity("Employer"), entity("Employee"), entity("Contractor")]
        kept = extraction(parties, [fact("Employer", "Employee")])
        self.assertEqual(misses(CASE, [kept], [SAID]), ["Not named by a fact: ['contractor']"])

    def test_a_list_named_as_one_entity_is_reported(self) -> None:
        joined = extraction(
            [entity("Employer"), entity("Employees and contractors")],
            [fact("Employer", "Employees and contractors")],
        )
        self.assertIn(
            "A list named as one entity: Employees and contractors", misses(CASE, [joined], [SAID])
        )

    def test_a_duty_given_to_several_parties_of_the_description_is_reported(self) -> None:
        case = CASE | {
            "description": "Duties of owners and trustees.",
            "passage": "<p>You must assess risks to employees and contractors.</p>",
            "named": [],
        }
        assess = fact("Owner", "Employee")
        stated = said("You must assess risks to employees and contractors.")
        text = "You must assess risks to employees and contractors."
        one = extraction([entity("Owner"), entity("Employee")], [assess], text, case)
        both = extraction(
            [entity("Owner"), entity("Trustee"), entity("Employee")],
            [assess, assess | {"subject": "Trustee"}],
            text,
            case,
        )
        self.assertEqual(misses(case, [one], [stated]), [])
        self.assertEqual(
            misses(case, [both], [stated]), ["Several parties addressed: Owner, Trustee"]
        )
        # A concept the description names is no party a duty is given to.
        with_concept = extraction(
            [entity("Owner"), entity("Trustee", "concept"), entity("Employee")],
            [assess, assess | {"subject": "Trustee"}],
            text,
            case,
        )
        self.assertEqual(misses(case, [with_concept], [stated]), [])

    def test_a_rule_left_out_or_cut_short_is_reported(self) -> None:
        case = CASE | {"states": ["assesses.*contractor"], "never_states": ["risks to employee"]}
        self.assertEqual(misses(case, [GOOD], [SAID]), ["Stated: risks to employee"])
        empty = misses(case, [extraction([], [])], [SAID])
        self.assertIn("Not stated: assesses.*contractor", empty)

    def test_a_rules_force_constraint_and_an_entitys_class_are_graded(self) -> None:
        text = (
            "Employers with more than 5 employees must assess risks to employees and contractors."
        )
        case = CASE | {"passage": f"<p>{text}</p>", "named": []}
        case |= {"forces": {"assess.*employee": "obligation"}}
        case |= {"constrained": {"assess.*employee": ["", "gt"]}}
        case |= {"classes": {"employer": "organization"}}
        bound = fact("Employer", "Employee") | {
            "statement": text,
            "constraints": [{"operator": "gt", "value": "5"}],
        }
        kept = extraction([entity("Employer", "organization"), entity("Employee")], [bound], text)
        self.assertEqual(misses(case, [kept], [said(text)]), [])
        advised = bound | {"force": "recommendation", "constraints": []}
        loose = extraction([entity("Employer"), entity("Employee")], [advised], text)
        self.assertEqual(
            misses(case, [loose], [said(text)]),
            [
                "Force not obligation: assess.*employee",
                "No constraint gt on any operand: assess.*employee",
                "Class not organization: employer",
            ],
        )

    def test_a_forbidden_name_counts_only_where_a_word_begins(self) -> None:
        case = CASE | {"never_named": ["page"], "named": []}
        named = (("Work stoppage", []), ("Page 3", ["Named: Page 3"]), ("Pages", ["Named: Pages"]))
        for name, found in (*named, ("Pagination", [])):
            text = f"Employers must assess risks. {name}."
            named = extraction(
                [entity("Employer"), entity(name, "concept")],
                [
                    fact("Employer", "Employee")
                    | {"object": name, "statement": f"Employer, {name}."}
                ],
                text,
            )
            stated = misses(case | {"passage": f"<p>{text}</p>"}, [named], [said(text)])
            self.assertEqual(stated, found)

    def test_a_rule_kept_without_its_value_is_reported(self) -> None:
        text = "Employers must assess risks to employees every 12 months."
        case = CASE | {"passage": f"<p>{text}</p>", "named": [], "values": {"assess": "12 months"}}
        timed = fact("Employer", "Employee") | {"statement": text}
        named = [entity("Employer"), entity("Employee")]
        valued = extraction(named, [timed | {"value": "every 12 months"}], text)
        bare = extraction(named, [timed], text)
        self.assertEqual(misses(case, [valued], [said(text)]), [])
        self.assertEqual(misses(case, [bare], [said(text)]), ["Not valued 12 months: assess"])

    def test_a_rule_a_page_break_cuts_is_scored_in_its_one_passage(self) -> None:
        pages = ["<p>Employers must</p>", "<p>assess risks.</p>"]
        case = CASE | {"pages": pages, "breaks": {"pages": pages, "joined": {"0": "text"}}}
        case |= {"description": "A guide.", "named": [["employer"]]}
        cut = fact("Employer", "Employer") | {"object": None}
        kept = extraction([entity("Employer")], [cut], "Employers must assess risks.", case)
        self.assertEqual(misses(case, [kept], [said("Employers must assess risks.")]), [])

    def test_facts_from_a_passage_that_states_none_are_reported(self) -> None:
        found = misses(CASE | {"no_facts": True}, [GOOD], [SAID])
        self.assertEqual(found, ["Facts from a passage that states none: 2"])

    def test_a_refused_case_is_reported_and_the_next_one_still_runs(self) -> None:
        from knowledge_assistant.clients.llm import Refused

        refused = Refused("Passage 0: the division of 1 blocks points past their words.")
        model = MagicMock(ainvoke=AsyncMock(return_value=GOOD))
        model.with_structured_output.return_value = model
        second = CASE | {"id": "second"}
        with (
            patch("knowledge_assistant.indexing.extract.chat_model", return_value=model),
            patch("check_extract.divide", AsyncMock(side_effect=[refused, (SAID, None)])),
        ):
            report, _ = asyncio.run(check_cases([CASE, second], None))
        self.assertEqual(report["results"], [{"id": "case", "misses": [f"Refused: {refused}"]}])

    def test_a_refusal_a_correction_put_right_stays_in_the_report(self) -> None:
        async def corrected(case: dict, recorded: object, tracker: object) -> tuple:
            tracker.refused.append("Passage 0: 1 parts of its extraction failed.")
            return case, [GOOD], [SAID], None

        with patch("check_extract._case", corrected):
            report, _ = asyncio.run(check_cases([CASE], None))
        self.assertEqual(report["results"], [])
        refused = {"case": ["Passage 0: 1 parts of its extraction failed."]}
        self.assertEqual(report["refusals"], refused)

    def test_a_page_case_is_asked_once_for_each_passage_its_pages_are_cut_into(self) -> None:
        case = CASE | {"pages": ["<p>Owners must</p>", "<p>report.</p><h2>Next</h2>"]}
        model = MagicMock(ainvoke=AsyncMock(return_value=GOOD))
        model.with_structured_output.return_value = model
        with (
            patch("knowledge_assistant.indexing.extract.chat_model", return_value=model),
            patch("knowledge_assistant.indexing.extract.keep_extractions", AsyncMock()),
            patch("check_extract.divide", AsyncMock(return_value=(SAID, None))),
            patch("check_extract.continued", AsyncMock(return_value=(case["pages"], {}))),
        ):
            asyncio.run(check_cases([case], None))
        asked = [json.loads(call.args[0][1][1]) for call in model.ainvoke.await_args_list]
        self.assertEqual(len(asked), 2)
        self.assertNotIn("previous_passage", asked[0])

    def test_every_case_states_its_expectations(self) -> None:
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        # Ten cases and up to two free slots, swapped for what the ten do not ask.
        self.assertIn(len(cases), (10, 11, 12))
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        for case in cases:
            self.assertLessEqual({"named", "never_named", "joined"}, set(case))
            self.assertEqual(len({"passage", "pages"} & set(case)), 1)


if __name__ == "__main__":
    unittest.main()
