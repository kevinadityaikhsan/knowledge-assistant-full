"""Offline checks of how the page scorer compares a reading with its key."""

import unittest

from check_pages import PAGES, faults

KEY = """<!-- optional: LOGO -->
<p>Do not give more than 1.5 g.</p>
<table><thead><tr><th>Indication</th><th>&gt;50 ml/min</th><th>30-49 ml/min</th>
<th>CRRT<sup>1</sup></th></tr></thead>
<tbody><tr><th scope="rowgroup" colspan="4">*Ertapenem (IV)</th></tr>
<tr><th scope="row">Adult</th><td colspan="2">1 g</td><td>-</td></tr></tbody>
<tbody><tr><th scope="rowgroup" colspan="4">*Doripenem (IV)</th></tr>
<tr><th scope="row">Adult</th><td>500 mg</td><td></td><td>-2.5 %</td></tr></tbody></table>
"""
READING = """<p><b>Do not give more than 1.5 g.</b></p>
<table><thead><tr><th>Indication</th><th>&gt;50 ml/min</th><th>30–49 ml/min</th>
<th>CRRT<sup>1</sup></th></tr></thead>
<tbody><tr><th scope="rowgroup" colspan="4">*Ertapenem (IV)</th></tr>
<tr><th scope="row">Adult</th><td colspan="2">1 g</td><td>–</td></tr></tbody>
<tbody><tr><th scope="rowgroup" colspan="4">*Doripenem (IV)</th></tr>
<tr><th scope="row">Adult</th><td>500 mg</td><td></td><td>−2.5%</td></tr></tbody></table>"""


class Scorer(unittest.TestCase):
    def test_every_key_page_agrees_with_itself(self) -> None:
        pages = {path.stem: path.read_text(encoding="utf-8") for path in PAGES.glob("*.html")}
        self.assertEqual(len(pages), 10)
        self.assertEqual(
            {name: faults(key, key) for name, key in pages.items()}, dict.fromkeys(pages, [])
        )

    def test_marks_spacing_and_kinds_of_dash_are_no_difference(self) -> None:
        self.assertEqual(faults(KEY, READING), [])
        self.assertEqual(faults(KEY, READING + "\n<p>Logo</p>"), [])
        self.assertEqual(faults(KEY, READING.replace("<td>–</td>", "<td></td>")), [])
        self.assertEqual(faults("<p>K<sup>+</sup> in ⃁ 000</p>", "<p>K⁺ in ⃁ 000</p>"), [])
        self.assertEqual(faults("<p>in ⃁ 000</p>", "<p>in 000</p>"), ["lost: ⃁ x1"])

    def test_each_kind_of_fault_is_found(self) -> None:
        for said, instead in {
            "1.5 g": "15 g",
            "not ": "",
            "&gt;50": "&lt;50",
            "−2.5%": "2.5%",
            "<sup>1</sup>": "1",
            "more than 1.5 g": "1.5 more than g",
            '<td colspan="2">1 g</td>': "<td>1 g</td><td></td>",
            "<td>500 mg</td><td></td>": "<td></td><td>500 mg</td>",
            "*Doripenem": "*Ertapenem",
        }.items():
            with self.subTest(said=said):
                self.assertIn(said, READING)
                self.assertTrue(faults(KEY, READING.replace(said, instead)))
        self.assertTrue(faults(KEY, READING + "\n<p>Review daily.</p>"))

    def test_a_value_has_the_titles_that_the_html_standard_gives_it(self) -> None:
        for said, instead in {
            "<th>&gt;50 ml/min</th>": "<td>&gt;50 ml/min</td>",
            "<th>30–49 ml/min</th>": "<th scope='colgroup'>30–49 ml/min</th>",
            '<th scope="row">Adult</th><td>500 mg': "<td>Adult</td><td>500 mg",
            '<th scope="rowgroup" colspan="4">*Doripenem (IV)</th>': (
                '<td colspan="4">*Doripenem (IV)</td>'
            ),
        }.items():
            with self.subTest(said=said):
                self.assertIn(said, READING)
                self.assertTrue(faults(KEY, READING.replace(said, instead)))
        # Titles of two groups of rows in one row group both head the rows below them.
        shared = READING.replace("</td></tr></tbody>\n<tbody>", "</td></tr>\n")
        self.assertEqual(shared.count("<tbody>"), 1)
        self.assertTrue(faults(KEY, shared))

    def test_a_cell_spanning_rows_is_one_value_under_the_titles_of_each(self) -> None:
        key = (
            "<table><thead><tr><th>Hazard</th><th>Who</th></tr></thead><tbody>"
            '<tr><th scope="row" rowspan="2">Fire</th><td>Staff</td></tr>'
            "<tr><td>Guests</td></tr></tbody></table>"
        )
        self.assertEqual(faults(key, key), [])
        self.assertTrue(faults(key, key.replace(' rowspan="2"', "")))

    def test_what_a_figure_means_counts_no_printed_word(self) -> None:
        key = "<figure><p>Initial therapy</p><p>Step two</p></figure>"
        meant = "<ul><li>Initial therapy → Step two</li></ul></figure>"
        self.assertEqual(faults(key, key.replace("</figure>", meant)), [])


if __name__ == "__main__":
    unittest.main()
