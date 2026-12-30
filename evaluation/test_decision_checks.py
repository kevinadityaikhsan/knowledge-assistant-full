"""Offline checks of how the decision scorer reads a proof's marks against its case."""

import unittest

from check_decisions import proof_misses

CASE = {"proves": ["500 mg Q24h"], "allowed": ["Levofloxacin"], "excludes": ["Q48h"]}


class Scorer(unittest.TestCase):
    def test_the_marked_cell_alone_misses_nothing(self) -> None:
        self.assertTrue(proof_misses(CASE, ["750 mg x 1 then 500 mg Q24h"])["ok"])

    def test_a_whole_row_holding_the_cell_and_its_neighbours_is_too_wide(self) -> None:
        row = "750 mg Q24h 750 mg X1 then 500 mg Q48h 750 mg x 1 then 500 mg Q24h"
        found = proof_misses(CASE, [row])
        self.assertEqual((found["missing"], found["extra"], found["marked"]), ([], [], [row]))

    def test_a_neighbouring_cell_is_extra_and_the_claim_unmarked(self) -> None:
        found = proof_misses(CASE, ["750 mg X1 then 500 mg Q48h"])
        self.assertEqual(found["missing"], ["500 mg Q24h"])
        self.assertFalse(found["ok"])


if __name__ == "__main__":
    unittest.main()
