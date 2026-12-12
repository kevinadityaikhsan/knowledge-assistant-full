"""Offline checks of how the table structure scorer reads a worksheet table against its case."""

import asyncio
import json
import unittest

from check_tables import CASES, DOCUMENTS, Answers, faults
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables.index import worksheet_tables
from knowledge_assistant.tables.structure import _fallback

WORKBOOK = "school-operations/Pupil absence tables - England 2018-2019.xlsx"


def header_tables(worksheet: str) -> list:
    """The worksheet's tables with header-derived names, as a structure the model left alone."""
    path = DOCUMENTS / WORKBOOK
    _, layouts, _ = worksheet_tables(spreadsheets.read(path.read_bytes(), "xlsx"))
    return [_fallback(found) for found in layouts if found.worksheet == worksheet]


class ReplayTests(unittest.TestCase):
    def test_recorded_answers_are_served_in_turn_until_they_run_out(self) -> None:
        answers = Answers({"book|Sheet": [{"tables": [], "left_out": []}, None]})
        answers.sheet = "book|Sheet"
        model = answers.chat_model("analyze").with_structured_output(dict)
        first = asyncio.run(model.ainvoke([]))
        self.assertEqual((first.tables, asyncio.run(model.ainvoke([]))), ([], None))
        with self.assertRaisesRegex(LookupError, "book|Sheet has no recorded answer 3"):
            asyncio.run(model.ainvoke([]))


class ScorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = header_tables("Table 3.1")

    def test_what_the_table_holds_meets_the_case(self) -> None:
        case = {
            "cell": "D14",
            "row_count": 8,
            "columns": {"B": {"types": ["category"]}},
            "rows": {"22": {"labels": {"B": "Total"}}},
            "values": {"D22": 3985705, "D14": 342621},
        }
        self.assertEqual(faults(case, self.tables), [])

    def test_each_wrong_fact_is_named(self) -> None:
        case = {
            "cell": "D14",
            "outside": ["D22"],
            "row_count": 9,
            "columns": {"D": {"types": ["count"]}, "Z": {"types": ["count"]}},
            "distinct_labels": [["D", "I"]],
            "rows": {"22": {"kinds": ["total"]}, "23": {"kinds": ["data"]}},
            "values": {"D22": 1},
        }
        found = faults(case, self.tables)
        self.assertEqual(len(found), 8, found)
        self.assertIn("a table holds D22", found)
        self.assertIn("row 23 is missing", found)

    def test_a_group_is_read_from_the_row_group_or_the_labels_carrying_a_heading(self) -> None:
        tables = header_tables("Table 1.2")
        self.assertEqual(faults({"cell": "D12", "rows": {"30": {"group": "primary"}}}, tables), [])
        wrong = faults({"cell": "D12", "rows": {"30": {"group": "secondary"}}}, tables)
        self.assertEqual(len(wrong), 1, wrong)

    def test_a_cell_no_table_holds_fails_the_case_at_once(self) -> None:
        self.assertEqual(faults({"cell": "A1"}, self.tables), ["0 tables hold A1"])

    def test_every_case_names_a_cell_and_known_fields(self) -> None:
        known = {"id", "workbook", "worksheet", "cell", "row_count", "outside", "columns"}
        known |= {"same_label", "distinct_labels", "rows", "values"}
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 10)
        for case in cases:
            self.assertLessEqual(set(case), known, case["id"])
            self.assertTrue((DOCUMENTS / case["workbook"]).exists(), case["id"])


if __name__ == "__main__":
    unittest.main()
