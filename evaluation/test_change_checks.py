"""Offline checks of how the version comparison scorer reads changes against its case."""

import json
import re
import unittest

from check_changes import CASES, misses

CASE = {
    "whole": True,
    "changes": [{"before": "30 days", "after": "14 days", "says": "14"}],
    "reads": r"\bthe\b",
}


def item(before: str | None, after: str | None, summary: str) -> dict:
    return {"before": before, "after": after, "summary": summary}


GOOD = item("Claim in 30 days.", "Claim in 14 days.", "Claims are now due in the first 14 days.")


class Scorer(unittest.TestCase):
    def test_the_expected_change_alone_misses_nothing(self) -> None:
        self.assertEqual(misses(CASE, [GOOD]), [])

    def test_a_change_left_out_or_shown_in_one_version_is_reported(self) -> None:
        self.assertEqual(len(misses(CASE, [])), 1)
        self.assertIn("Not found", misses(CASE, [GOOD | {"before": None}])[0])

    def test_a_summary_that_misstates_the_change_is_reported(self) -> None:
        wrong = GOOD | {"summary": "Claims are due in the same month."}
        self.assertEqual(misses(CASE, [wrong]), [f"Misstated: {wrong['summary']}"])
        strict = CASE | {"changes": [CASE["changes"][0] | {"never_says": "due"}]}
        self.assertEqual(misses(strict, [GOOD]), [f"Misstated: {GOOD['summary']}"])

    def test_a_change_the_versions_do_not_make_is_reported_where_all_are_listed(self) -> None:
        false = item(None, "Page 4", "The page is new.")
        self.assertEqual(misses(CASE, [GOOD, false]), ["Not a change: The page is new."])
        self.assertEqual(misses(CASE | {"whole": False}, [GOOD, false]), [])

    def test_a_summary_in_another_language_is_reported(self) -> None:
        spanish = GOOD | {"summary": "El plazo pasa a 14 días."}
        self.assertEqual(misses(CASE, [spanish]), [f"In another language: {spanish['summary']}"])

    def test_a_side_holding_words_its_change_excludes_is_too_wide(self) -> None:
        change = {"before": "500 mg Q24h", "excludes": "Q48h"}
        case = {"changes": [change], "whole": False, "reads": "."}
        cell = {"summary": "x", "before": "CRRT: 750 mg x 1 then 500 mg Q24h", "after": None}
        row = cell | {"before": "750 mg Q48h CRRT: 750 mg x 1 then 500 mg Q24h"}
        self.assertEqual(misses(case, [cell]), [])
        self.assertEqual(misses(case, [row]), [f"Not found: {change}"])

    def test_every_case_expects_words_its_pages_hold(self) -> None:
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        # Ten cases and up to two free slots, swapped for what the ten do not ask.
        self.assertIn(len({case["id"] for case in cases}), (10, 11, 12))
        for case in cases:
            pages = {"before": " ".join(case["previous"]), "after": " ".join(case["new"])}
            for change in case["changes"]:
                for side in pages.keys() & change.keys():
                    flat = " ".join(pages[side].split())
                    self.assertIsNotNone(re.search(change[side], flat), (case["id"], change))


if __name__ == "__main__":
    unittest.main()
