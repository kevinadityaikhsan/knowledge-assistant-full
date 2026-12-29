"""What a page's file witnesses of its reading, and which blocks a second reading confirms."""

import pytest

from knowledge_assistant.indexing.page_compare import picture_only, rows, unconfirmed
from knowledge_assistant.indexing.page_file import PageFile


def printed(text: str) -> PageFile:
    words = " ".join(text.split())
    return PageFile(words, words, [], hidden=False, blank=False)


PRINTED = printed("Give the dose of 5 mg to any person21 at once")


@pytest.mark.parametrize(
    ("record", "loose"),
    [
        ("<p>Give the dose of 5 mg to any person<sup>21</sup> at once</p>", set()),
        ("<p>Give the dose of 5 mg</p><p>to any person<sup>21</sup>, 40 a day</p>", {1}),
        ("<p>Give the dose of 5.0 mg to any person<sup>21</sup> at once</p>", {0}),
        ("<p>Give the dose</p><p>pasien tekanan darah tinggi obat</p>", {1}),
    ],
    ids=["printed", "a figure of a picture", "a figure the file prints otherwise", "a scan"],
)
def test_a_block_the_file_does_not_print_whole_is_picture_only(record: str, loose: set) -> None:
    assert picture_only(record, PRINTED) == loose


@pytest.mark.parametrize(
    ("prints", "reads"),
    [
        (
            "Employee injuries reported in 2025/26.²",
            "Employee injuries reported in 2025/26.<sup>2</sup>",
        ),
        (
            "Employee injuries reported in 2025/26.2",
            "Employee injuries reported in 2025/26.<sup>2</sup>",
        ),
        ("higher than pre-pandemic rates.¹", "higher than pre-pandemic rates.<sup>1</sup>"),
        ("higher than pre-pandemic rates.1", "higher than pre-pandemic rates.<sup>1</sup>"),
        ("Obat-obatan diberikan masing-masing", "Obat-obatan diberikan masing-masing"),
        ("Public admin/defence and education", "Public admin/defence and education"),
        ("kg CO₂e/tonne", "kg CO2e/tonne"),
        ("Overview of RWA.............5", "Overview of RWA 5"),
    ],
    ids=[
        "a raised character after a point",
        "a raised mark drawn higher",
        "a note's character after a word",
        "a note's mark drawn higher",
        "words a dash joins",
        "words a slash joins",
        "a lowered digit read flat",
        "a contents line's leader",
    ],
)
def test_a_printed_block_is_witnessed_however_its_file_parts_or_raises_its_words(
    prints: str, reads: str
) -> None:
    assert picture_only(f"<p>{reads}</p>", printed(prints)) == set()


@pytest.mark.parametrize(
    "reads",
    [
        "Give 5 kg of the drug, no more than 2 ml an hour.",
        "Give 5 mg of the drug, no more than 2 dl an hour.",
        "Give 5 mg of the drug, or more than 2 ml an hour.",
        "Give 5 mg of the drug, more than 2 ml an hour.",
        "Give 5 mg of the drug, no more than 2 ml an hour an hour.",
    ],
    ids=["a unit changed", "a short unit changed", "a word swapped", "a word left out", "doubled"],
)
def test_a_block_is_witnessed_only_by_its_every_word_printed_in_its_order(reads: str) -> None:
    page = printed("Give 5 mg of the drug, no more than 2 ml an hour. Take it or leave it.")
    assert picture_only("<p>Give 5 mg of the drug, no more than 2 ml an hour.</p>", page) == set()
    assert picture_only(f"<p>{reads}</p>", page) == {0}


def test_a_rows_cells_are_each_printed_in_order_wherever_the_file_prints_them() -> None:
    # A file may print a row's cells apart and in another order, so each cell is its own run.
    page = printed("Controls spills cleaned at once Hazard Slips and trips")
    row = "<table><tr><td>Slips and trips</td><td>spills cleaned at once</td></tr></table>"
    assert picture_only(row, page) == set()
    swapped = "<table><tr><td>Slips and trips</td><td>spills cleaned at night</td></tr></table>"
    assert picture_only(swapped, page) == {0}


def test_what_a_figure_means_and_what_a_reading_could_not_read_are_picture_only() -> None:
    page = printed("Injury 28% Ill health 72% Cost")
    chart = "<figure><table><tr><th>Injury</th><td>28%</td></tr></table></figure><p>Cost</p>"
    assert picture_only(chart, page) == {0}
    assert picture_only("<p>Cost [unreadable]</p>", printed("Cost unreadable")) == {0}


@pytest.mark.parametrize(
    ("second", "doubted"),
    [
        ("<p>5 mg A day</p><p>40</p>", set()),
        ("<p>5 mg a day</p><p>49</p>", {1}),
        ("<p>5 mg a week</p><p>40</p>", {0}),
        ("<p>5 mg a day</p><p>4.0</p>", {1}),
        ("<p>5 mg a day, not more</p><p>40</p>", {0}),
    ],
    ids=["the same", "another figure", "another word", "a point", "a word left out"],
)
def test_a_picture_only_block_is_confirmed_by_a_second_reading_alike(
    second: str, doubted: set
) -> None:
    assert unconfirmed("<p>5 mg a day</p><p>40</p>", second, {0, 1}) == doubted


def test_a_block_the_file_witnesses_needs_no_second_reading() -> None:
    assert unconfirmed("<p>5 mg a day</p><p>40</p>", "<p>Other</p>", {1}) == {1}


def test_a_row_is_confirmed_by_a_second_reading_of_its_cells_in_order() -> None:
    head = "<table><tr><th>Age</th><th>Oral</th><th>IV</th></tr><tr><td>Adult</td>"
    one = f"{head}<td>40</td><td></td></tr></table>"
    other = f"{head}<td></td><td>40</td></tr></table>"
    assert unconfirmed(one, one, set()) == set()
    assert unconfirmed(one, other, set()) == {1}
    # A label written as a title in one reading and as a value in the other reads alike.
    row = "<table><tr><th>Age</th><th>Oral</th></tr><tr>{}<td>40</td></tr></table>"
    titled, plain = row.format('<th scope="row">Adult</th>'), row.format("<td>Adult</td>")
    assert unconfirmed(titled, plain, set()) == set()


def test_a_row_the_second_reading_writes_as_a_column_reads_alike() -> None:
    cells = "<tr><td>{}</td><td>{}</td></tr>"
    held = f"<table>{cells.format('Injury', '28%')}{cells.format('Ill health', '72%')}</table>"
    turned = f"<table>{cells.format('Injury', 'Ill health')}{cells.format('28%', '72%')}</table>"
    swapped = f"<table>{cells.format('Injury', 'Ill health')}{cells.format('72%', '28%')}</table>"
    assert unconfirmed(held, turned, set()) == set()
    assert unconfirmed(held, swapped, set()) == {0, 1}


def test_text_a_reading_could_not_read_is_never_confirmed() -> None:
    held = "<p>Dose [unreadable] mg</p>"
    assert unconfirmed(held, held, {0}) == {0}


def test_a_records_rows_are_found_among_its_blocks() -> None:
    record = "<h2>Doses</h2><table><tr><th>Age</th></tr><tr><td>Adult</td></tr></table><p>End</p>"
    assert rows(record) == {1, 2}
