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
GOOD = "Suicides are **not** reportable.\n| Back | 38% | 182,000 |\n## Do\n## Check"


class Scorer(unittest.TestCase):
    def test_a_faithful_transcript_misses_nothing(self) -> None:
        self.assertEqual(misses(CASE, GOOD), [])

    def test_a_dropped_negation_is_missing(self) -> None:
        self.assertTrue(misses(CASE, GOOD.replace("**not** ", ""))[0].startswith("Missing"))

    def test_a_value_split_from_its_label_is_not_on_one_line(self) -> None:
        split = GOOD.replace("| Back | 38% | 182,000 |", "| Back |\n| 38% | 182,000 |")
        self.assertTrue(misses(CASE, split)[0].startswith("Not on one line"))

    def test_an_indented_line_belongs_to_the_list_item_it_continues(self) -> None:
        looped = {"together": [["reviewed", "meeting"]]}
        self.assertEqual(misses(looped, "8. Plan reviewed\n   Return to the meeting"), [])
        self.assertNotEqual(misses(looped, "8. Plan reviewed\nReturn to the meeting"), [])

    def test_sections_out_of_order_are_reported(self) -> None:
        swapped = GOOD.replace("## Do\n## Check", "## Check\n## Do")
        self.assertTrue(misses(CASE, swapped)[0].startswith("Not in reading order"))

    def test_an_estimated_value_is_a_number_the_page_does_not_print(self) -> None:
        estimated = GOOD + "\nConstruction is about 2,100."
        self.assertEqual(misses(CASE, estimated), ["Numbers the page does not print: ['2,100']"])

    def test_every_case_names_its_page_and_a_check(self) -> None:
        for case in json.loads(CASES.read_text(encoding="utf-8")):
            self.assertTrue(case["document"] and case["page"] >= 1, case["id"])
            checks = ("verbatim", "together", "ordered", "printed_numbers")
            self.assertTrue(any(case.get(key) for key in checks), case["id"])


if __name__ == "__main__":
    unittest.main()
