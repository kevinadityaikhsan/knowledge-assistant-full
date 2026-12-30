"""Offline checks of the statement split scorer and of its cases."""

import json
import unittest

from check_statements import CASES, cell_text, misses
from knowledge_assistant.indexing.statements import Statement, aligned, blocks
from knowledge_assistant.shared.html import printed

CASE = {"statements": [["", "<b>Report</b> it."], ["■", "Keep it."]], "leads": []}


class Scorer(unittest.TestCase):
    def test_the_expected_statements_miss_nothing_whatever_their_spaces_or_markup(self) -> None:
        held = [
            {"label": "", "text": "Report\nit.", "leads": False},
            {"label": "■", "text": "Keep  it.", "leads": False},
        ]
        self.assertEqual(misses(CASE, held), [])

    def test_a_lead_in_missed_or_added_is_reported(self) -> None:
        held = [
            {"label": "", "text": "Report it.", "leads": True},
            {"label": "■", "text": "Keep it.", "leads": False},
        ]
        self.assertEqual(misses(CASE, held), ["Expected lead-ins [], got ['Report it.']"])
        self.assertEqual(misses(CASE | {"leads": ["Report it."]}, held), [])

    def test_a_cut_label_or_word_that_differs_is_reported(self) -> None:
        joined = [{"label": "", "text": "Report it. Keep it.", "leads": False}]
        unlabelled = [
            {"label": "", "text": "Report it.", "leads": False},
            {"label": "", "text": "Keep it.", "leads": False},
        ]
        self.assertEqual(len(misses(CASE, joined)), 1)
        self.assertEqual(len(misses(CASE, unlabelled)), 1)

    def test_a_cells_statements_are_read_from_its_rows_parts(self) -> None:
        case = {"cell": [1, 1], "statements": CASE["statements"], "leads": []}
        case["text"] = (
            "<table><tr><th>A</th><th>B</th></tr>"
            "<tr><td>x</td><td><b>Report</b> it.<br/>■ Keep it.</td></tr></table>"
        )
        parts = {"1": [["", "<b>Report</b> it.", False], ["■", "Keep it.", False]]}
        held = [{"block": 0, "label": "", "text": "-"}, {"block": 1, "label": "", "text": "-"}]
        self.assertEqual(misses(case, [held[0], held[1] | {"parts": parts}]), [])
        self.assertEqual(len(misses(case, held)), 1)

    def test_each_case_reads_as_one_block_or_cell_its_statements_rebuild(self) -> None:
        for case in json.loads(CASES.read_text(encoding="utf-8")):
            block = cell_text(case) if "cell" in case else blocks(case["text"])[0]["text"]
            if "cell" not in case:
                self.assertEqual(len(blocks(case["text"])), 1, case["id"])
            said = [
                Statement(label=label, text=text, leads=printed(text) in case["leads"])
                for label, text in case["statements"]
            ]
            self.assertIsNotNone(aligned(block, said), case["id"])
            self.assertLessEqual(
                set(case["leads"]), {printed(text) for _, text in case["statements"]}
            )


if __name__ == "__main__":
    unittest.main()
