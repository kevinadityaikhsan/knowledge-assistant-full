"""Offline checks of the statement split scorer and of its cases."""

import json
import unittest

from check_statements import CASES, misses
from knowledge_assistant.indexing.statements import Statement, aligned, blocks

CASE = {"statements": [["", "**Report** it."], ["■", "Keep it."]]}


class Scorer(unittest.TestCase):
    def test_the_expected_statements_miss_nothing_whatever_their_spaces_or_markup(self) -> None:
        held = [{"label": "", "text": "Report\nit."}, {"label": "■", "text": "Keep  it."}]
        self.assertEqual(misses(CASE, held), [])

    def test_a_cut_label_or_word_that_differs_is_reported(self) -> None:
        joined = [{"label": "", "text": "Report it. Keep it."}]
        unlabelled = [{"label": "", "text": "Report it."}, {"label": "", "text": "Keep it."}]
        self.assertEqual(len(misses(CASE, joined)), 1)
        self.assertEqual(len(misses(CASE, unlabelled)), 1)

    def test_each_case_reads_as_one_block_its_statements_rebuild(self) -> None:
        for case in json.loads(CASES.read_text(encoding="utf-8")):
            [block] = blocks(case["text"])
            said = [Statement(label=label or None, text=text) for label, text in case["statements"]]
            # The first statement's label also holds the list marker the parser reads.
            if said[0].label:
                said[0].label = said[0].label.removeprefix(block["label"]).strip() or None
            self.assertIsNotNone(aligned(block["text"], said), case["id"])


if __name__ == "__main__":
    unittest.main()
