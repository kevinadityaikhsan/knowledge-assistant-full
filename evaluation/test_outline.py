# /// script
# requires-python = ">=3.13"
# dependencies = ["pypdf==6.20.0"]
# ///
"""Offline checks for scoring a document's outline against a hand-made one."""

import unittest

import check_outline

CASE = {
    "id": "guide",
    "title": ["Staff guide"],
    "complete": True,
    "contents_pages": [2],
    "required": [["1. Duties", None], ["Reporting", "1. Duties"], ["2. Records", None]],
    "optional": ["Table 1 Contacts"],
}


class ScoreTests(unittest.TestCase):
    def test_a_matching_outline_passes_with_its_title_as_no_parent(self) -> None:
        paths = [
            ["Staff guide", "Duties", "Reporting"],
            ["Staff guide", "2 Records", "Table 1 Contacts"],
        ]
        result = check_outline.score(paths, [2], CASE)
        self.assertEqual(result["found"], "3/3")
        self.assertTrue(check_outline.passed(result))

    def test_missed_false_and_misplaced_headings_and_kept_contents_fail(self) -> None:
        paths = [["Duties"], ["Duties", "Records"], ["Duties", "Phone list"]]
        result = check_outline.score(paths, [], CASE)
        self.assertEqual(result["missed"], ["Reporting"])
        self.assertEqual(result["false"], ["Phone list"])
        self.assertEqual(result["wrong_parents"], ["Duties › Records"])
        self.assertFalse(check_outline.passed(result))

    def test_headings_beyond_an_incomplete_case_are_counted_apart(self) -> None:
        paths = [["Duties", "Reporting"], ["Duties", "Extra"], ["Records"]]
        result = check_outline.score(paths, [2], CASE | {"complete": False})
        self.assertEqual((result["false"], result["unlisted"]), ([], 1))
        self.assertTrue(check_outline.passed(result))

    def test_a_cut_heading_matches_only_when_it_keeps_most_of_the_text(self) -> None:
        listed = "Support for pupils with medical conditions or SEND with poor attendance"
        self.assertTrue(check_outline.same(listed[:56], listed, close=True))
        chart = "Overall absence by type of school, England, time series"
        self.assertFalse(check_outline.same("Overall absence", chart, close=True))
        self.assertTrue(check_outline.same("**3. Illness**", "Illness"))


if __name__ == "__main__":
    unittest.main()
