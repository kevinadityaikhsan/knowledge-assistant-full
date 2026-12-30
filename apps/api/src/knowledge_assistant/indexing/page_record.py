"""A page as the knowledge base stores it: HTML of the words, signs and structure it prints."""

from collections.abc import Iterable
from typing import NamedTuple

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from knowledge_assistant.clients.llm import Refused
from knowledge_assistant.shared.html import ELEMENTS, INLINE, elements, outside, standard
from knowledge_assistant.shared.table_grid import MOST_COLUMNS, MOST_ROWS, one_grid, scope_of

# The attributes a record holds, which state where a table's cell stands.
ATTRIBUTES = ("scope", "rowspan", "colspan")
# The scopes whose header cells a record's own elements give, as a column group needs `colgroup`.
SCOPES = {"col", "row", "rowgroup"}
# The values each span may take, a valid non-negative integer within the standard's table model.
SPANS = {"colspan": range(1, MOST_COLUMNS + 1), "rowspan": range(MOST_ROWS + 1)}
# Parts of a page that hold blocks, so text standing in them outside any block makes a paragraph.
PARTS = ["header", "footer", "section", "figure"]
# The marks that open a fenced block of Markdown, which a reading's HTML never holds.
FENCES = ("```", "~~~")
GRID = "Each table's cells must make one grid, every row covering each column once."
# An element no record holds can be a sign the page prints, which the reading left unescaped.
HOLDS = "The reading holds what a record doesn't, a printed < being written &lt;:"
# The attribute that marks a stored block which neither the file nor a second reading confirms.
UNCONFIRMED = "data-unconfirmed"


def _spans(tag: Tag) -> list[str]:
    faults = []
    for name, allowed in SPANS.items():
        if (stated := tag.get(name)) is None:
            continue
        if not (stated.isascii() and stated.isdigit() and int(stated) in allowed):
            most = allowed.stop - 1
            faults.append(f'`{name}="{stated}"`, not a number from {allowed.start} to {most}')
    return faults


def cell_faults(part: BeautifulSoup | Tag) -> list[str]:
    """The scopes and spans a piece of a record's table states that a record's cells can't."""
    found = []
    for tag in part.find_all(True):
        if tag.has_attr("scope") and scope_of(tag) not in SCOPES:
            found.append(f'`scope="{tag["scope"]}"`')
        found += _spans(tag)
    return found


def _faults(soup: BeautifulSoup) -> list[str]:
    """What the parsed reading holds that a record doesn't, in words the model can put right."""
    found = outside(soup, ELEMENTS, ATTRIBUTES) + cell_faults(soup)
    # A table's head is its rows of titles, so a cell there that prints something is a title.
    if any(cell.get_text().strip() for cell in soup.select("thead td")):
        found.append("a `td` that prints text in a `thead`, where each title is a `th`")
    return sorted(set(found))


def _paragraphs(part: BeautifulSoup | Tag) -> None:
    """Each run of text and inline elements outside any block made the paragraph it implies."""
    run: list[NavigableString | Tag] = []
    for node in [*part.contents, None]:
        if isinstance(node, NavigableString) or (isinstance(node, Tag) and node.name in INLINE):
            run.append(node)
            continue
        if "".join(part.get_text() for part in run).strip():
            paragraph = Tag(name="p")
            run[0].insert_before(paragraph)
            for part in run:
                paragraph.append(part.extract())
        run = []


def record(reading: str) -> str:
    """The model's reading of a page as the HTML a record holds, refused where it holds more."""
    if reading.lstrip().startswith(FENCES):
        raise Refused("The reading must be the HTML fragment alone, without a code fence.")
    soup, faults = standard(reading)
    if faults := faults + _faults(soup):
        raise Refused(HOLDS, "; ".join(faults) + ".")
    tables = soup.find_all("table")
    if any(table.find("table") for table in tables) or not all(map(one_grid, tables)):
        raise Refused(GRID)
    # The standard reads a run of phrasing content as a paragraph, which a record states.
    for part in [soup, *soup.find_all(PARTS)]:
        _paragraphs(part)
    return str(soup).strip()


class Page(NamedTuple):
    """A page's record and the ids of the kept answers it was made from."""

    record: str
    answers: list[str]


def document_record(pages: Iterable[Page]) -> str:
    """The document's pages as one HTML file, each in a section naming its number and answers."""
    return "".join(
        f'<section data-page="{number}" data-answers="{" ".join(page.answers)}">\n'
        f"{page.record}\n</section>\n"
        for number, page in enumerate(pages, start=1)
    )


def marked(record: str, doubted: set[int]) -> str:
    """The record with each doubted block marked as unconfirmed."""
    if not doubted:
        return record
    soup = BeautifulSoup(record, "html.parser")
    for n, (_, tag, _) in enumerate(elements(soup)):
        if n in doubted:
            tag[UNCONFIRMED] = ""
    return str(soup)


def unmarked(passage: str) -> tuple[str, list[int]]:
    """The passage without its marks, and the places of its unconfirmed blocks in reading order."""
    if UNCONFIRMED not in passage:
        return passage, []
    soup = BeautifulSoup(passage, "html.parser")
    found = [n for n, (_, tag, _) in enumerate(elements(soup)) if tag.has_attr(UNCONFIRMED)]
    for tag in soup.find_all(attrs={UNCONFIRMED: True}):
        del tag[UNCONFIRMED]
    return str(soup), found
