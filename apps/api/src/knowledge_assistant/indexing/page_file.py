"""What a page's file shows by itself: its printed text, its drawn tables and its picture."""

import ctypes
import html
import io
import logging
import math
import unicodedata
import warnings
from typing import NamedTuple

import camelot
import pypdfium2 as pdfium
import pypdfium2.raw as raw
from PIL.Image import Image

POINTS_PER_INCH = 72
# Dots an inch of a page's picture, the least that OCR guidance, as Tesseract's, asks of print.
DOTS = 300
# Camelot's reader reports each oddity of a font, none of which moves a drawn line.
logging.getLogger("playa").setLevel(logging.ERROR)
# The two warnings camelot gives for a page it finds no table on, every other one left to show.
NO_TABLE = r"No tables found on page-|page-\d+ is image-based"
# A raised or lowered mark's size and shift in its text's em, as CSS, TeX and font tables set it.
SCRIPT_SIZE = (0.5, 1 / 1.2)
# A PDF holds a real number to about five significant digits, so a ratio of two moves by 1e-4.
PRECISION = 1e-4
LEAST_RAISE = 0.229
LEAST_LOWERING = 0.066
# A glyph belongs to the nearer line, the conventional leading being 120% of the type's size.
LINE = 0.6
# The narrowest and widest word spaces the measured fonts design.
NARROWEST_SPACE = 0.176
WIDEST_SPACE = 0.6


class DrawnCell(NamedTuple):
    """A cell between a table's drawn lines, with the row it starts in and what it covers."""

    row: int
    rows: int
    columns: int
    text: str


class PageFile(NamedTuple):
    # Every word the page prints, in its file's order and one space apart.
    printed: str
    # The same words written as HTML, each raised or lowered run in `sup` or `sub`.
    marked: str
    tables: list[list[DrawnCell]]
    # Text the file holds and never prints, as the scanner's own guess behind a scan's picture is.
    hidden: bool
    # A page that prints nothing, for which the model still finds something to say.
    blank: bool


def as_shown(pdf: bytes) -> bytes:
    """The PDF with all that lies on its pages, such as a form's answers, made part of them."""
    held = io.BytesIO()
    with pdfium.PdfDocument(pdf) as document:
        # The document's form draws the answers that a program saved without a drawing of them.
        document.init_forms()
        for page in document:
            if raw.FPDFPage_Flatten(page, raw.FLAT_NORMALDISPLAY) == raw.FLATTEN_FAIL:
                raise pdfium.PdfiumError("A page's form and notes couldn't be made part of it.")
            page.close()
        document.save(held)
    return held.getvalue()


def _shown(character: str) -> bool:
    """Whether a character draws something, one newer than Python's own tables included."""
    # A control or a format sign, such as a soft hyphen, draws nothing.
    return unicodedata.category(character) not in ("Cc", "Cf")


class _Glyph(NamedTuple):
    text: str
    baseline: float
    size: float
    left: float
    right: float


def _glyph(words: pdfium.PdfTextPage, at: int, text: str) -> _Glyph:
    # The text matrix scales the font and sets the baseline, which the font size alone doesn't show.
    matrix = raw.FS_MATRIX()
    raw.FPDFText_GetMatrix(words, at, ctypes.byref(matrix))
    size = raw.FPDFText_GetFontSize(words, at) * math.hypot(matrix.c, matrix.d)
    # The loose box spans the glyph's advance, where type sets the next glyph against it.
    left, _, right, _ = words.get_charbox(at, loose=True)
    return _Glyph(text, matrix.f, size, left, right)


def _shift(glyphs: list[_Glyph | None], at: int) -> str:
    """sup or sub where a glyph is set as a raised or lowered mark of the larger text beside it."""
    me = glyphs[at]
    for before, side in ((True, reversed(range(at))), (False, range(at + 1, len(glyphs)))):
        last = me
        for other in (glyphs[n] for n in side if glyphs[n]):
            larger = me.size <= other.size * SCRIPT_SIZE[1] * (1 + PRECISION)
            gap = last.left - other.right if before else other.left - last.right
            # A mark's glyphs and the text it follows touch, and text it leads stands a space away.
            reach = WIDEST_SPACE if larger and not before else NARROWEST_SPACE
            if not -NARROWEST_SPACE < gap / max(last.size, other.size) < reach:
                break
            if not larger:
                last = other
                continue
            shift = (me.baseline - other.baseline) / other.size
            if me.size < other.size * SCRIPT_SIZE[0] * (1 - PRECISION) or abs(shift) >= LINE:
                break
            if shift >= LEAST_RAISE:
                return "sup"
            if -shift >= LEAST_LOWERING:
                return "sub"
            break
    return ""


def _characters(page: pdfium.PdfPage) -> tuple[str, str, bool]:
    """The words the page prints, as text and as HTML, and whether it holds text it never prints."""
    words = page.get_textpage()
    glyphs: list[_Glyph | None] = []
    hidden = False
    for at in range(words.count_chars()):
        # pdfium gives a hyphen printed at the end of a line as a control character of its own.
        hyphen = raw.FPDFText_IsHyphen(words, at)
        text = "-" if hyphen else chr(raw.FPDFText_GetUnicode(words, at))
        if text.isspace():
            glyphs.append(None)
        elif not _shown(text):
            continue
        elif raw.FPDFTextObj_GetTextRenderMode(raw.FPDFText_GetTextObject(words, at)) == (
            raw.FPDF_TEXTRENDERMODE_INVISIBLE
        ):
            hidden = True
        else:
            glyphs.append(_glyph(words, at, text))
    plain, marked, run = [], [], ""
    for at, glyph in enumerate(glyphs):
        shift = _shift(glyphs, at) if glyph else ""
        if shift != run:
            marked.append((f"</{run}>" if run else "") + (f"<{shift}>" if shift else ""))
            run = shift
        plain.append(glyph.text if glyph else " ")
        marked.append(html.escape(glyph.text, quote=False) if glyph else " ")
    marked.append(f"</{run}>" if run else "")
    return " ".join("".join(plain).split()), " ".join("".join(marked).split()), hidden


def _cells(table: camelot.core.Table) -> list[DrawnCell]:
    """The table's cells, those that no line parts as one."""
    grid, found, held = table.cells, [], set()
    for row, line in enumerate(grid):
        for column in range(len(line)):
            if (row, column) in held:
                continue
            right, low = column, row
            while right + 1 < len(line) and not line[right].right:
                right += 1
            while low + 1 < len(grid) and not grid[low][column].bottom:
                low += 1
            inside = [(r, c) for r in range(row, low + 1) for c in range(column, right + 1)]
            held.update(inside)
            words = " ".join(grid[r][c].text for r, c in inside).split()
            found.append(DrawnCell(row, low - row + 1, right - column + 1, " ".join(words)))
    return found


def _image(page: pdfium.PdfPage, dots: int) -> Image:
    return page.render(scale=dots / POINTS_PER_INCH, grayscale=True).to_pil()


def read(pdf: bytes) -> PageFile:
    """What the one page of `pdf` shows by itself."""
    with pdfium.PdfDocument(pdf) as document:
        printed, marked, hidden = _characters(document[0])
        darkest, lightest = (0, 1) if printed else _image(document[0], DOTS).getextrema()
    with warnings.catch_warnings():
        # A page without text, a scan included, draws no table camelot can read, which is no fault.
        warnings.filterwarnings("ignore", message=NO_TABLE, category=UserWarning)
        tables = camelot.read_pdf(io.BytesIO(pdf), flavor="lattice")
    cells = [_cells(table) for table in tables]
    return PageFile(printed, "" if hidden else marked, cells, hidden, darkest == lightest)


def picture(pdf: bytes, dots: int) -> bytes:
    """The one page of `pdf` as a grey PNG picture drawn at `dots` an inch."""
    held = io.BytesIO()
    with pdfium.PdfDocument(pdf) as document:
        _image(document[0], dots).save(held, "PNG", resolution=dots)
    return held.getvalue()
