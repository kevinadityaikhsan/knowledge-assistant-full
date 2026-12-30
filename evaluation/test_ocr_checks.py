"""Offline checks of how the transcription scorer reads a transcript against its case."""

import json
import unittest

from check_ocr import CASES, misses

CASE = {
    "verbatim": ["Suicides are not reportable"],
    "together": [["Back", "38%", "182,000"]],
    "ordered": ["Do", "Check"],
    "printed_numbers": ["38%", "182,000"],
}
ROW = "<tr><td>Back</td><td>38%</td><td>182,000</td></tr>"
GOOD = f"<p>Suicides are <b>not</b> reportable.</p><table>{ROW}</table><h2>Do</h2><h2>Check</h2>"


class Scorer(unittest.TestCase):
    def test_a_faithful_transcript_misses_nothing(self) -> None:
        self.assertEqual(misses(CASE, GOOD), [])

    def test_a_dropped_negation_is_missing(self) -> None:
        self.assertTrue(misses(CASE, GOOD.replace("<b>not</b> ", ""))[0].startswith("Missing"))

    def test_a_value_split_from_its_label_is_not_in_one_block(self) -> None:
        split = GOOD.replace(ROW, "<tr><td>Back</td></tr><tr><td>38%</td><td>182,000</td></tr>")
        self.assertTrue(any(m.startswith("Not in one block") for m in misses(CASE, split)))

    def test_a_cell_across_rows_stands_in_each_row_it_spans(self) -> None:
        spans = {"together": [["Bleach", "Rubber gloves"]]}
        first = "<tr><td rowspan='2'>Fumes Bleach</td><td>Doors open</td></tr>"
        rows = f"{first}<tr><td>Rubber gloves</td></tr>"
        self.assertEqual(misses(spans, f"<table>{rows}</table>"), [])

    def test_a_line_break_inside_a_list_item_keeps_it_one_block(self) -> None:
        looped = {"together": [["reviewed", "meeting"]]}
        item = "<ol><li>8. Plan reviewed<br>Return to the meeting</li></ol>"
        self.assertEqual(misses(looped, item), [])
        apart = "<ol><li>8. Plan reviewed</li></ol><p>Return to the meeting</p>"
        self.assertNotEqual(misses(looped, apart), [])

    def test_sections_out_of_order_are_reported(self) -> None:
        swapped = GOOD.replace("<h2>Do</h2><h2>Check</h2>", "<h2>Check</h2><h2>Do</h2>")
        self.assertTrue(misses(CASE, swapped)[0].startswith("Not in reading order"))

    def test_an_estimated_value_is_a_number_the_page_does_not_print(self) -> None:
        estimated = GOOD + "<p>Construction is about 2,100.</p>"
        self.assertEqual(misses(CASE, estimated), ["Numbers the page does not print: ['2,100']"])

    def test_a_table_whose_rows_cover_different_columns_is_refused(self) -> None:
        head = "<thead><tr><th scope='col'>2025/26</th></tr></thead>"
        body = "<tbody><tr><th scope='row'>Back</th><td>38%</td></tr></tbody>"
        ragged = f"<table>{head}{body}</table>"
        self.assertTrue(misses({}, ragged)[0].startswith("Refused: "))
        whole = ragged.replace("<tr><th scope='col'>", "<tr><td></td><th scope='col'>")
        self.assertEqual(misses({}, whole), [])

    def test_every_case_names_its_page_and_a_check(self) -> None:
        for case in json.loads(CASES.read_text(encoding="utf-8")):
            self.assertTrue(case["document"] and case["page"] >= 1, case["id"])
            checks = ("verbatim", "together", "ordered", "printed_numbers")
            self.assertTrue(any(case.get(key) for key in checks), case["id"])


if __name__ == "__main__":
    unittest.main()
