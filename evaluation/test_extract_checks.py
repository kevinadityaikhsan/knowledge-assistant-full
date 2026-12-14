"""Offline checks of how the extraction scorer reads an extraction against its case."""

import json
import unittest

from check_extract import CASES, misses
from knowledge_assistant.indexing.extract import Extraction

CASE = {
    "id": "case",
    "title": "Guide",
    "description": "Duties of employers.",
    "passage": "Employers must assess risks to employees and contractors.",
    "named": [["employer"]],
    "never_named": ["guide"],
    "linked": [["employee"], ["contractor"]],
    "joined": ["employees and contractors"],
}


def entity(name: str, kind: str = "role") -> dict:
    return {"name": name, "surface": name, "type": kind, "description": "-", "aliases": []}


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
        self.assertEqual(misses(CASE, kept), ["Not linked by a fact: ['contractor']"])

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
            "linked": [],
        }
        one = extraction([entity("Owner"), entity("Employee")], [])
        both = extraction([entity("Owner"), entity("Trustee")], [])
        self.assertEqual(misses(case, one), [])
        self.assertEqual(misses(case, both), ["Several parties addressed: Owner, Trustee"])

    def test_facts_from_a_passage_that_states_none_are_reported(self) -> None:
        found = misses(CASE | {"no_facts": True}, GOOD)
        self.assertEqual(found, ["Facts from a passage that states none: 2"])

    def test_every_case_states_its_expectations(self) -> None:
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 10)
        self.assertEqual(len({case["id"] for case in cases}), 10)
        for case in cases:
            self.assertLessEqual({"named", "never_named", "linked", "joined", "passage"}, set(case))


if __name__ == "__main__":
    unittest.main()
