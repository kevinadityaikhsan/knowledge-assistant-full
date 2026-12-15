"""Offline checks of how the extraction scorer reads an extraction against its case."""

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from check_extract import CASES, check_cases, misses
from knowledge_assistant.indexing.extract import Extraction

CASE = {
    "id": "case",
    "title": "Guide",
    "description": "Duties of employers.",
    "passage": "Employers must assess risks to employees and contractors.",
    "named": [["employer"], ["employee"], ["contractor"]],
    "never_named": ["guide"],
    "joined": ["employees and contractors"],
}


def entity(name: str, kind: str = "role") -> dict:
    return {"name": name, "surface": name, "type": kind, "aliases": []}


def fact(subject: str, target: str) -> dict:
    return {
        "subject": subject,
        "predicate": "responsible_for",
        "object": target,
        "value": None,
        "condition": None,
        "statement": f"{subject} assesses risks to {target}.",
        "quote": "Employers must assess risks to employees and contractors.",
    }


def extraction(entities: list[dict], facts: list[dict]) -> Extraction:
    return Extraction.model_validate({"entities": entities, "facts": facts})


GOOD = extraction(
    [entity("Employer"), entity("Employee"), entity("Contractor")],
    [fact("Employer", "Employee"), fact("Employer", "Contractor")],
)


class Scorer(unittest.TestCase):
    def test_one_fact_per_listed_entity_misses_nothing(self) -> None:
        self.assertEqual(misses(CASE, GOOD), [])

    def test_a_listed_entity_only_in_a_statement_is_not_linked(self) -> None:
        kept = extraction(GOOD.model_dump()["entities"], [fact("Employer", "Employee")])
        self.assertEqual(misses(CASE, kept), ["Not named by a fact: ['contractor']"])

    def test_a_list_named_as_one_entity_is_reported(self) -> None:
        joined = extraction(
            [entity("Employer"), entity("Employees and contractors")],
            [fact("Employer", "Employees and contractors")],
        )
        self.assertIn("A list named as one entity: Employees and contractors", misses(CASE, joined))

    def test_a_duty_given_to_several_parties_of_the_description_is_reported(self) -> None:
        case = CASE | {
            "description": "Duties of owners and trustees.",
            "passage": "You must assess risks to employees and contractors.",
            "named": [],
        }
        assess = fact("Owner", "Employee") | {"quote": case["passage"]}
        one = extraction([entity("Owner"), entity("Employee")], [assess])
        both = extraction(
            [entity("Owner"), entity("Trustee"), entity("Employee")],
            [assess, assess | {"subject": "Trustee"}],
        )
        self.assertEqual(misses(case, one), [])
        self.assertEqual(misses(case, both), ["Several parties addressed: Owner, Trustee"])

    def test_a_rule_left_out_or_cut_short_is_reported(self) -> None:
        case = CASE | {"states": ["assesses.*contractor"], "never_states": ["risks to employee"]}
        self.assertEqual(misses(case, GOOD), ["Stated: risks to employee"])
        self.assertIn("Not stated: assesses.*contractor", misses(case, extraction([], [])))

    def test_a_rule_the_passage_before_begins_may_name_its_party_there(self) -> None:
        case = CASE | {"previous": "Employers must", "passage": "assess risks."}
        cut = fact("Employer", "Employer") | {"quote": "assess risks.", "object": None}
        kept = extraction([entity("Employer")], [cut])
        case |= {"description": "A guide.", "named": [["employer"]]}
        self.assertEqual(misses(case, kept), [])
        self.assertEqual(
            misses(case | {"previous": ""}, kept), ["Not named by a fact: ['employer']"]
        )

    def test_facts_from_a_passage_that_states_none_are_reported(self) -> None:
        found = misses(CASE | {"no_facts": True}, GOOD)
        self.assertEqual(found, ["Facts from a passage that states none: 2"])

    def test_a_case_is_asked_with_the_passage_before_it_and_only_once(self) -> None:
        case = CASE | {"previous": "Duties of owners.", "section": None}
        model = MagicMock(ainvoke=AsyncMock(return_value=GOOD))
        model.with_structured_output.return_value = model
        with (
            patch("knowledge_assistant.indexing.extract.chat_model", return_value=model),
            patch("knowledge_assistant.indexing.extract.keep_extraction", AsyncMock()),
        ):
            asyncio.run(check_cases([case], None))
        [request] = [json.loads(call.args[0][1][1]) for call in model.ainvoke.await_args_list]
        self.assertEqual(request["previous_passage"], "Duties of owners.")

    def test_every_case_states_its_expectations(self) -> None:
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 10)
        self.assertEqual(len({case["id"] for case in cases}), 10)
        for case in cases:
            self.assertLessEqual({"named", "never_named", "joined", "passage"}, set(case))


if __name__ == "__main__":
    unittest.main()
