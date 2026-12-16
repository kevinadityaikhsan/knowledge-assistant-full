"""Offline checks of how the table structure scorer reads a worksheet table against its case."""

import asyncio
import json
import unittest

from openpyxl.utils.cell import get_column_letter, range_boundaries

from check_tables import CASES, DOCUMENTS, Answers, faults
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import specify, structure
from knowledge_assistant.tables.layout import position
from knowledge_assistant.tables.structure import Column, ColumnRole, Table, plain

WORKBOOK = "school-operations/Pupil absence tables - England 2018-2019.xlsx"
# Each worksheet's table range, header rows and label columns.
SPECIFIED = {"Table 3.1": ("B7:V22", [7, 8, 9], "B"), "Table 1.2": ("B7:H80", [7, 8], "BC")}


def header_tables(worksheet: str) -> list[Table]:
    """The worksheet's table as a specification naming only its range and headers reads it."""
    sheet = next(
        s
        for s in spreadsheets.read((DOCUMENTS / WORKBOOK).read_bytes(), "xlsx")
        if s.name == worksheet
    )
    cell_range, header_rows, labels = SPECIFIED[worksheet]
    grid = {position(cell): cell for row in sheet.rows for cell in row}
    left, top, right, bottom = range_boundaries(cell_range)
    used = sorted({c for r, c in grid if top <= r <= bottom and left <= c <= right})
    roles = [
        ColumnRole(
            letter=letter,
            name=f"c_{letter.lower()}",
            type="category" if letter in labels else "measure",
            label=letter,
            unit="",
            period="",
            parent="",
        )
        for letter in map(get_column_letter, used)
    ]
    spec = structure.TableSpec(
        cell_range=cell_range,
        header_rows=header_rows,
        title="",
        description="",
        columns=roles,
        rows=[],
        measures=[],
        marks=[],
    )
    layout = specify._layout(spec, sheet, grid, 0, 10**9, "")
    columns = []
    for role in roles:
        header = {**layout.labels, **layout.values}[role.letter]
        label = plain(header.split(" / ")[-1])
        columns.append(Column(role.letter, role.name, header, role.type, label))
    return [Table(layout, "", "", columns, set(), set(), set())]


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
            "notes": {"2018/19": "revised"},
            "values": {"D22": 1},
        }
        found = faults(case, self.tables)
        self.assertEqual(len(found), 9, found)
        self.assertIn("2018/19 has no note of revised", found)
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
        known |= {"same_label", "distinct_labels", "rows", "notes", "values"}
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 10)
        for case in cases:
            self.assertLessEqual(set(case), known, case["id"])
            self.assertTrue((DOCUMENTS / case["workbook"]).exists(), case["id"])


if __name__ == "__main__":
    unittest.main()
