"""A transcribed page's tables and links, written as every later step reads them."""

import pytest

from knowledge_assistant.indexing.page_markdown import markdown

HEAD = "<tr><th>Hazard</th><th>Harm</th><th>Action</th></tr>"


def _rows(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("|")]


def test_a_cell_is_written_in_every_row_it_spans_and_in_no_other() -> None:
    table = (
        f"<table>{HEAD}"
        '<tr><td rowspan="2"><strong>Substances</strong><p>Fumes</p><p>Acid</p></td>'
        "<td>Irritation</td><td>None</td></tr>"
        "<tr><td>Burns</td><td>Wear gloves</td></tr>"
        "<tr><td>Fire</td><td>Smoke</td><td>Drill</td></tr></table>"
    )
    assert _rows(markdown(table)) == [
        "| Hazard | Harm | Action |",
        "|---|---|---|",
        "| Substances<br>Fumes<br>Acid | Irritation | None |",
        "| Substances<br>Fumes<br>Acid | Burns | Wear gloves |",
        "| Fire | Smoke | Drill |",
    ]


def test_a_cell_that_spans_columns_is_written_once_and_short_rows_keep_their_columns() -> None:
    table = (
        '<table><tr><th>Group</th><th colspan="2">Rate</th></tr>'
        '<tr><td rowspan="2">Boys</td><td colspan="2">4.7</td></tr><tr><td>4.8</td></tr></table>'
    )
    assert _rows(markdown(table)) == [
        "| Group | Rate |  |",
        "|---|---|---|",
        "| Boys | 4.7 |  |",
        "| Boys | 4.8 |  |",
    ]


@pytest.mark.parametrize(
    ("cell", "text"),
    [
        ("<ul><li>Check\n  daily.</li><li>Report</li></ul>", "• Check daily.<br>• Report"),
        ("Every week<br><br>or month", "Every week<br>or month"),
        ("Order boots.\n<hr>\nBrief staff.", "Order boots.<br>Brief staff."),
        ("<p>Wear</p> <p><b>gloves</b> always</p>", "Wear<br>gloves always"),
        ("500<sup>1</sup> people", "500<sup>1</sup> people"),
        ("pay &lt; 5 days &amp; R&amp;D", "pay < 5 days & R&D"),
        ("", ""),
    ],
    ids=["list", "breaks", "rules", "paragraphs", "footnote mark", "entities", "empty"],
)
def test_a_cell_keeps_its_lines_and_signs(cell: str, text: str) -> None:
    assert (
        _rows(markdown(f"<table>{HEAD}<tr><td>{cell}</td></tr></table>"))[2] == f"| {text} |  |  |"
    )


def test_the_text_around_tables_stays_and_each_table_stands_apart() -> None:
    table = "<table><tr><td>A</td></tr><tr><td>B</td></tr></table>"
    text = markdown(f"# Title &amp; more\n{table}\nBetween\n{table}\nAfter &lt; 3")
    assert text == (
        "# Title & more\n\n| A |\n|---|\n| B |\n\nBetween\n\n| A |\n|---|\n| B |\n\nAfter < 3"
    )
    assert markdown("No table | here") == "No table | here"
    assert markdown("<table></table>") == ""


@pytest.mark.parametrize(
    ("written", "printed"),
    [
        ("the [figures on our site](unreadable URL).", "the figures on our site."),
        ("the [figures](https://www.example.org/a_(b)/) here", "the figures here"),
        ("[www.example.org/risk](https://www.example.org/risk)", "www.example.org/risk"),
        ("<table><tr><td>See [examples](#)</td></tr></table>", "| See examples |\n|---|"),
        ("under section 5[2](a) and 6[12](iv)", "under section 5[2](a) and 6[12](iv)"),
        ("- [ ](tick one) or [x](done today)", "- [ ](tick one) or [x](done today)"),
    ],
    ids=["unreadable", "invented", "printed address", "in a table", "legal reference", "tick box"],
)
def test_a_link_is_the_words_the_page_prints(written: str, printed: str) -> None:
    assert markdown(written) == printed
