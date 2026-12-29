"""What a reader sees of a passage's HTML: its words and signs, its blocks, and the places cited."""

import copy
import re
from collections.abc import Iterable
from typing import NamedTuple

from bs4 import BeautifulSoup, Comment
from bs4.element import Tag
from selectolax.lexbor import LexborHTMLParser

# The characters kept on each side of a quote, as its words can stand elsewhere on the page too.
AROUND = 32
# Where a page break falls inside a block that it cuts, which prints no sign of its own.
PAGE_BREAK = '<span data-page-break=""></span>'
# A Unicode noncharacter, which no text interchanges, standing where a passage's page turns.
TURN = "\ufdd0"
# A page-break mark with the spaces beside it, which a reading of the passage writes as one space.
BROKEN = re.compile(rf"[ \t]*{re.escape(PAGE_BREAK)}[ \t]*")
ASCII_WHITESPACE = re.compile(r"[\t\n\f\r ]+")
# A raised or lowered digit says something else than a flat one, as in 10⁹ and log₁₀5.
SCRIPT = re.compile(r"[0-9+−,\s-]+")
RAISED = str.maketrans("0123456789+-−", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻")
LOWERED = str.maketrans("0123456789+-−", "₀₁₂₃₄₅₆₇₈₉₊₋₋")
HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
# The blocks a passage is read in, each with the kind of statement it holds.
KINDS = {
    **dict.fromkeys([*HEADINGS, "caption", "figcaption"], "heading"),
    "p": "paragraph",
    "li": "item",
    "tr": "row",
}
# The record's elements that run inside a line of text, phrasing content in the HTML standard.
INLINE = ("sup", "sub", "b", "i", "br")
# The elements a record holds and the prompt names, each meaning what the HTML standard defines.
ELEMENTS = (
    *HEADINGS, "p", "ul", "ol", "li", "header", "footer", "section",
    "figure", "figcaption", "table", "caption", "thead", "tbody", "tr", "th", "td", *INLINE,
)  # fmt: skip
# Elements whose text a line keeps apart from the text beside them.
APART = [*KINDS, "ul", "ol", "td", "th", "table", "section", "header", "footer", "figure"]
# The elements that part the words beside them as a line prints them, every other one running on.
PARTING = {"br", *APART}


def _fragment(fragment: str) -> str:
    """The fragment as the HTML standard's fragment parsing algorithm writes it in a body."""
    parsed = LexborHTMLParser(fragment, is_fragment=True, fragment_tag="body")
    nodes = parsed.root.iter(include_text=True) if parsed.root is not None else []
    return "".join(node.html or "" for node in nodes)


def standard(fragment: str) -> tuple[BeautifulSoup, list[str]]:
    """A model's HTML as the HTML standard reads it in a body, and what that reading loses."""
    soup = BeautifulSoup(_fragment(fragment), "html.parser")
    # The standard drops a tag the text ends in, which a sign added after it shows by joining it.
    closed = BeautifulSoup(_fragment(f"{fragment}>"), "html.parser").get_text().endswith(">")
    return soup, [] if closed else ["text ending inside a tag"]


def outside(
    part: BeautifulSoup | Tag, allowed: Iterable[str], attributes: Iterable[str] = ()
) -> list[str]:
    """The elements, attributes and comments a piece of HTML holds beyond the allowed ones."""
    allowed, attributes = set(allowed), set(attributes)
    found = {f"`{tag.name}`" for tag in part.find_all(True) if tag.name not in allowed}
    for tag in part.find_all(True):
        found |= {f"`{name}` on `{tag.name}`" for name in tag.attrs if name not in attributes}
    if part.find(string=lambda text: isinstance(text, Comment)):
        found.add("a comment")
    return sorted(found)


def _scripted(mark: Tag) -> str:
    """A raised or lowered mark's text: digits raised or lowered, a raised word set apart."""
    text = mark.get_text()
    if SCRIPT.fullmatch(text):
        return text.translate(RAISED if mark.name == "sup" else LOWERED)
    # Lowered letters read the same as flat ones, as in Cmax, and a raised one marks a note.
    return text if mark.name == "sub" else f" {text}"


def _line(tag: Tag, breaks: str = " ") -> str:
    """The words and signs a reader sees in the element, a line break written as `breaks`."""
    tag = copy.copy(tag)
    for mark in tag.find_all(["sup", "sub"]):
        mark.replace_with(_scripted(mark))
    # HTML collapses a run of ASCII whitespace to one space, so only a line break parts lines.
    for text in tag.find_all(string=True):
        text.replace_with(ASCII_WHITESPACE.sub(" ", text))
    for line in tag.find_all("br"):
        line.replace_with("\n")
    # A page break stands where the next page's words begin, so it parts words as a space does.
    for mark in tag.find_all(attrs={"data-page-break": True}):
        mark.replace_with(" ")
    for part in tag.find_all(APART):
        part.insert_before(" ")
        part.insert_after(" ")
    lines = (" ".join(line.split()) for line in tag.get_text().split("\n"))
    return breaks.join(filter(None, lines))


def _own(tag: Tag) -> Tag:
    """The block without the blocks it holds, as an item holds the list under it."""
    if tag.name == "tr" or not tag.find(list(KINDS)):
        return tag
    own = copy.copy(tag)
    for inner in own.find_all(list(KINDS)):
        if not inner.decomposed:
            inner.decompose()
    return own


def elements(soup: BeautifulSoup) -> list[tuple[str, Tag, Tag]]:
    """Each block's kind, its element in the soup and what it holds of its own."""
    found = []
    for tag in soup.find_all(list(KINDS)):
        if tag.find_parent("tr") is None and _line(own := _own(tag)):
            found.append((KINDS[tag.name], tag, own))
    return found


def blocks(passage: str) -> list[tuple[str, Tag]]:
    """The passage's blocks in reading order with their kinds, a table's row whole."""
    return [(kind, own) for kind, _, own in elements(BeautifulSoup(passage, "html.parser"))]


def meant(kind: str, tag: Tag) -> bool:
    """Whether a block says what a figure means and doesn't print, as its rows and items do."""
    return kind in ("row", "item") and tag.find_parent("figure") is not None


def row_cells(row: Tag) -> list[Tag]:
    """A table row's own cells in order."""
    return row.find_all(["td", "th"], recursive=False)


def _spoken(
    soup: BeautifulSoup, tag: Tag, said: list[dict], found: tuple[dict, dict, dict], n: int
) -> None:
    """Writes each statement into the emptied element as a span with the id a model cites."""
    texts, places, sources = found
    for at, statement in enumerate(said):
        key = f"s{sum(key[0] == 's' for key in texts) + 1}"
        span = soup.new_tag("span", id=key)
        span.append(BeautifulSoup(statement["text"], "html.parser"))
        label = f"{statement['label']} " if statement["label"] else ""
        tag.extend([" " if at else "", label, span])
        texts[key], places[key] = printed(f"{label}{statement['text']}"), n
        sources[key] = (f"{label}{statement['text']}", statement.get("page"))


class Cited(NamedTuple):
    """A passage as a model cites it, and each place's text, block, and markup with its page."""

    marked: str
    texts: dict[str, str]
    blocks: dict[str, int]
    sources: dict[str, tuple[str, int | None]]


def cited(passage: str, statements: list[dict]) -> Cited:
    """The passage with an id on each place a model cites, with each place's text and block."""
    soup = BeautifulSoup(passage, "html.parser")
    texts: dict[str, str] = {}
    places: dict[str, int] = {}
    sources: dict[str, tuple[str, int | None]] = {}
    for n, (kind, tag, _) in enumerate(elements(soup)):
        said = [statement for statement in statements if statement["block"] == n]
        if kind == "row":
            # A cell that says several things is cited by its statements, any other cell whole.
            parts = {int(at): held for s in said for at, held in s.get("parts", {}).items()}
            for at, cell in enumerate(row_cells(tag)):
                if at in parts:
                    cell.clear()
                    divided = [{"label": label, "text": text} for label, text, _ in parts[at]]
                    _spoken(soup, cell, divided, (texts, places, sources), n)
                    continue
                cell["id"] = f"c{sum(key[0] == 'c' for key in texts) + 1}"
                texts[cell["id"]], places[cell["id"]] = _line(cell), n
                sources[cell["id"]] = (cell.decode_contents(), None)
            continue
        # A list an item holds is a block of its own, which stays where it stands.
        held = [child for child in tag.find_all(True, recursive=False) if child.find(list(KINDS))]
        tag.clear()
        _spoken(soup, tag, said, (texts, places, sources), n)
        tag.extend(held)
    # A model reads the passage as it prints, without the marks of where its page breaks fall.
    return Cited(unbroken(str(soup)), texts, places, sources)


def unbroken(text: str) -> str:
    """A piece of a passage with each page-break mark read as the space it stands for."""
    return BROKEN.sub(" ", text)


def on_pages(text: str, page: int | None) -> dict:
    """A quote's page, and the words it prints on each page where a page break cuts it."""
    parts = page_parts(text, page)
    if len(parts) > 1:
        return {"page": parts[0]["page"], "parts": parts}
    return {"page": parts[0]["page"] if parts else page}


def page_parts(text: str, page: int | None) -> list[dict]:
    """The words a piece of a passage prints on each page it runs over, from its first page."""
    if page is None or PAGE_BREAK not in text:
        return []
    soup = BeautifulSoup(text, "html.parser")
    for mark in soup.find_all(attrs={"data-page-break": True}):
        mark.replace_with(f" {TURN} ")
    pieces = (" ".join(piece.split()) for piece in _line(soup).split(TURN))
    return [{"text": words, "page": page + at} for at, words in enumerate(pieces) if words]


def quoted(texts: list[str], chosen: Iterable[int]) -> list[dict]:
    """The chosen texts of a passage's places in order, each with the words around it."""
    # The words around a quote tell apart its places on a page that prints it more than once.
    return [
        {
            "text": texts[n],
            "before": " ".join(texts[:n])[-AROUND:],
            "after": " ".join(texts[n + 1 :])[:AROUND],
        }
        for n in chosen
    ]


def _shown(kind: str, tag: Tag) -> str:
    if kind == "row":
        return "\t".join(_line(cell) for cell in tag.find_all(["td", "th"], recursive=False))
    return _line(tag, "\n")


def seen(passage: str) -> str:
    """The text a browser shows: each block on its own line, a row's cells apart by a tab."""
    return "\n".join(_shown(kind, tag) for kind, tag in blocks(passage))


def printed(text: str, breaks: str = " ") -> str:
    """The words and signs a reader sees in a piece of a passage or a model's copy, on one line."""
    if "<" not in text and "&" not in text:
        return " ".join(text.split())
    return _line(BeautifulSoup(text, "html.parser"), breaks)
