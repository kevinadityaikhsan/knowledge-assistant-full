"""What a page's file shows by itself, on pages drawn for each case."""

import io

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import FreeText
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    TextStringObject,
)

from knowledge_assistant.indexing.page_file import DrawnCell, _shown, as_shown, picture, read

# Three columns and three rows, the first title over the last two columns.
GRID = """
40 260 m 340 260 l S 40 230 m 340 230 l S 40 200 m 340 200 l S 40 170 m 340 170 l S
40 170 m 40 260 l S 140 170 m 140 260 l S 340 170 m 340 260 l S 240 170 m 240 230 l S
"""


def pdf_page(content: str, turned: int = 0) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    fonts = DictionaryObject({NameObject("/F1"): font})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
    stream = DecodedStreamObject()
    stream.set_data(content.encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    page.rotate(turned)
    held = io.BytesIO()
    writer.write(held)
    return held.getvalue()


def text(words: str, x: float, y: float, mode: int = 0, size: float = 10) -> str:
    return f"BT /F1 {size} Tf {mode} Tr {x} {y} Td ({words}) Tj ET\n"


def written(writer: PdfWriter) -> bytes:
    held = io.BytesIO()
    writer.write(held)
    return held.getvalue()


def form(*answers: str, ask: str = "Name:") -> bytes:
    """A page that asks for each answer, with a field that a viewer draws the answer in."""
    asks = "".join(text(ask, 20, 260 - 40 * n) for n in range(len(answers)))
    writer = PdfWriter(clone_from=io.BytesIO(pdf_page(asks)))
    fields = ArrayObject()
    for n, answer in enumerate(answers):
        field = {
            "/Type": NameObject("/Annot"),
            "/Subtype": NameObject("/Widget"),
            "/FT": NameObject("/Tx"),
            "/T": TextStringObject(f"field {n}"),
            "/V": TextStringObject(answer),
            "/DA": TextStringObject("/Helv 10 Tf 0 g"),
            "/Rect": ArrayObject(map(FloatObject, (80, 255 - 40 * n, 380, 275 - 40 * n))),
        }
        fields.append(
            writer._add_object(DictionaryObject({NameObject(k): v for k, v in field.items()}))
        )
    writer.pages[0][NameObject("/Annots")] = fields
    font = writer.pages[0]["/Resources"]["/Font"]["/F1"]
    resources = {NameObject("/Font"): DictionaryObject({NameObject("/Helv"): font})}
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject(
        {
            NameObject("/Fields"): fields,
            NameObject("/NeedAppearances"): BooleanObject(True),
            NameObject("/DR"): DictionaryObject(resources),
        }
    )
    return written(writer)


def test_what_is_typed_into_a_form_is_part_of_the_page() -> None:
    page = as_shown(form("Maria Hartono", "2 mol/L"))
    file = read(page)
    assert "Maria Hartono" in file.printed and "2 mol/L" in file.printed
    assert not PdfReader(io.BytesIO(page)).get_fields()
    # The picture shows it too, as its answer's place is no longer white.
    empty = as_shown(form("", ""))
    assert picture(page, 300) != picture(empty, 300)


def test_a_page_that_holds_an_answer_alone_is_not_blank() -> None:
    page = form("Maria Hartono", ask="")
    assert read(page).blank and not read(as_shown(page)).blank


def test_a_note_put_on_a_page_is_part_of_its_text() -> None:
    drawing = PdfReader(io.BytesIO(pdf_page(text("Car park B", 5, 5)))).pages[0]
    drawn = DecodedStreamObject()
    drawn.set_data(drawing.get_contents().get_data())
    drawn[NameObject("/Subtype")] = NameObject("/Form")
    drawn[NameObject("/BBox")] = ArrayObject(map(FloatObject, (0, 0, 100, 20)))
    drawn[NameObject("/Resources")] = drawing["/Resources"]
    writer = PdfWriter()
    writer.add_blank_page(width=400, height=300)
    note = FreeText(text="Car park B", rect=(40, 200, 140, 220))
    note[NameObject("/AP")] = DictionaryObject({NameObject("/N"): writer._add_object(drawn)})
    writer.add_annotation(0, note)
    assert not read(written(writer)).printed
    assert read(as_shown(written(writer))).printed == "Car park B"


@pytest.mark.parametrize("turned", [0, 90])
def test_a_page_without_a_form_is_shown_as_it_was(turned: int) -> None:
    page = pdf_page(GRID + text("Fees", 50, 180) + text("Guess", 20, 20, mode=3), turned)
    shown = as_shown(page)
    assert read(shown) == read(page) and picture(shown, 300) == picture(page, 300)


def test_the_page_prints_its_characters_sideways_ones_included() -> None:
    upright = "BT /F1 10 Tf 0 1 -1 0 30 40 Tm (Seen) Tj ET\n"
    assert read(pdf_page(upright + text("Side 5", 100, 100), turned=90)).printed == "Seen Side 5"


def test_text_that_the_page_never_prints_is_told_and_left_out() -> None:
    page = pdf_page(text("Printed", 20, 280) + text("Guess", 20, 250, mode=3))
    file = read(page)
    assert file.hidden and file.printed == "Printed"
    # The model is given no text of such a page, as the text it holds is a guess.
    assert file.marked == ""


def test_a_drawn_table_states_which_cells_no_line_parts() -> None:
    words = text("Item", 50, 240) + text("2025", 220, 240) + text("Fees", 50, 180)
    page = pdf_page(GRID + words + text("17.8", 150, 180) + text("-2.0", 250, 180))
    (table,) = read(page).tables
    assert table[:2] == [DrawnCell(0, 1, 1, "Item"), DrawnCell(0, 1, 2, "2025")]
    assert table[-2:] == [DrawnCell(2, 1, 1, "17.8"), DrawnCell(2, 1, 1, "-2.0")]


@pytest.mark.parametrize(
    ("content", "blank"),
    [("", True), (text("Unseen", 20, 280, mode=3), True), (GRID, False), (text("a", 9, 9), False)],
    ids=["nothing", "hidden text alone", "lines", "a letter"],
)
def test_a_page_that_prints_nothing_is_blank(content: str, blank: bool) -> None:
    assert read(pdf_page(content)).blank == blank


def test_a_raised_or_lowered_run_is_marked_by_its_size_and_baseline() -> None:
    page = pdf_page(
        text("Give the dose", 20, 250)
        + text("21", 82, 254, size=6)
        + text("at once, CO", 100, 250)
        + text("2", 153.6, 248, size=6)
        + text("emissions", 162, 250)
    )
    file = read(page)
    assert file.marked == "Give the dose<sup>21</sup> at once, CO<sub>2</sub> emissions"
    assert file.printed == "Give the dose21 at once, CO2 emissions"


def test_small_print_on_its_own_line_is_neither_raised_nor_lowered() -> None:
    page = pdf_page(text("Body text", 20, 250) + text("12 See the guidance", 20, 230, size=7))
    assert read(page).marked == "Body text 12 See the guidance"


# Helvetica's advance widths place each glyph where the next is set against it.
LEVEL_END = 20 + 93.38


def test_a_raised_mark_set_against_its_texts_last_sign_is_raised() -> None:
    page = pdf_page(text("at consolidated level.", 20, 250) + text("12", LEVEL_END, 254, size=6))
    assert read(page).marked == "at consolidated level.<sup>12</sup>"


def test_a_notes_raised_mark_a_space_before_its_text_is_raised() -> None:
    page = pdf_page(text("12", 20, 254, size=6) + text("See the guidance", 20 + 6.67 + 2.78, 250))
    assert read(page).marked == "<sup>12</sup> See the guidance"


def test_a_subscript_lowered_as_libreoffice_sets_it_is_lowered() -> None:
    # LibreOffice lowers a subscript by 0.08 to 0.12 of an em, so a Word file's CO2 reads this way.
    page = pdf_page(text("CO", 20, 250) + text("2", 35, 249.1, size=5.8) + text("level", 40, 250))
    assert read(page).marked == "CO<sub>2</sub> level"


def test_text_an_indent_past_a_larger_sign_is_no_mark_of_it() -> None:
    # A list's larger bullet sets its item's text an indent away on a baseline of its own.
    bullet = text("o", 20, 250, size=12)
    page = pdf_page(bullet + text("starting out", 20 + 6.67 + 11.16, 251.5))
    assert read(page).marked == "o starting out"


def test_text_under_larger_print_on_the_line_above_is_neither_raised_nor_lowered() -> None:
    page = pdf_page(text("126", 20, 262, size=24) + text("Workers killed", 20, 250, size=12))
    assert read(page).marked == "126 Workers killed"


def test_smaller_text_an_em_or_more_from_larger_text_is_neither_raised_nor_lowered() -> None:
    page = pdf_page(
        text("Water and", 20, 256) + text("Waste", 20, 248) + text("-", 80, 252, size=8)
    )
    assert read(page).marked == "Water and Waste -"


def test_a_hyphen_printed_at_the_end_of_a_line_stays() -> None:
    page = pdf_page(text("first aid for non-", 20, 250) + text("employees, but", 20, 238))
    assert read(page).marked == "first aid for non-employees, but"


def test_the_text_given_to_the_model_writes_a_printed_sign_as_html_does() -> None:
    page = pdf_page(text("ALT < ULN & AST > 3", 20, 250))
    assert read(page).marked == "ALT &lt; ULN &amp; AST &gt; 3"


@pytest.mark.parametrize(
    ("character", "shown"),
    [("\u20c1", True), ("\ue000", True), ("A", True), ("\x02", False), ("\u00ad", False)],
    ids=["newer than python's tables", "private glyph", "letter", "control", "soft hyphen"],
)
def test_only_a_character_known_to_draw_nothing_is_left_out(character: str, shown: bool) -> None:
    assert _shown(character) == shown


def test_only_camelot_s_no_table_warnings_are_silenced() -> None:
    import re

    from knowledge_assistant.indexing.page_file import NO_TABLE

    assert re.match(NO_TABLE, "No tables found on page-1")
    assert re.match(NO_TABLE, "page-3 is image-based, camelot only works on text-based pages.")
    assert not re.match(NO_TABLE, "camelot.read_pdf: auto-detected per-page flavors {1: 'lattice'}")
