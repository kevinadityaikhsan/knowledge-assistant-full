"""Assemble the technical guide as a self-contained HTML document."""

from __future__ import annotations

import argparse
import re
import sys
from html import escape
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).resolve().parent
REPOSITORY = BASE.parents[1]
DIAGRAM = re.compile(r"\{\{diagram:([a-z0-9-]+)\}\}")


class Document(HTMLParser):
    """Collect headings, identifiers, links, and source references."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.sources: list[str] = []
        self.headings: list[tuple[str, str]] = []
        self.heading: str | None = None
        self.heading_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        identifier = values.get("id")
        if identifier:
            if identifier in self.ids:
                raise ValueError(f"Duplicate HTML id: {identifier}")
            self.ids.add(identifier)
        if tag in {"script", "iframe"} or (tag == "link" and values.get("rel") == "stylesheet"):
            raise ValueError("The guide uses inline styles and diagrams without scripts.")
        if tag in {"img", "image"}:
            raise ValueError("Use inline SVG diagrams in the portable guide.")
        if tag == "h2" and identifier:
            self.heading = identifier
            self.heading_text = []
        if (link := values.get("href")) and link.startswith("#"):
            self.links.append(link[1:])
        if source := values.get("data-source"):
            self.sources.append(source)

    def handle_data(self, data: str) -> None:
        if self.heading is not None:
            self.heading_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "h2" and self.heading is not None:
            self.headings.append((self.heading, " ".join("".join(self.heading_text).split())))
            self.heading = None


def inspect(document: str, repository: Path = REPOSITORY) -> Document:
    parsed = Document()
    parsed.feed(document)
    missing = set(parsed.links) - parsed.ids
    if missing:
        raise ValueError(f"Unknown section links: {', '.join(sorted(missing))}")
    for source in parsed.sources:
        target = (repository / source).resolve()
        if repository.resolve() not in target.parents or not target.is_file():
            raise ValueError(f"Unknown repository source: {source}")
        if target.name.startswith(".env") or ".local" in target.parts:
            raise ValueError(f"Private files cannot be source references: {source}")
    return parsed


def build(base: Path = BASE, repository: Path = REPOSITORY) -> str:
    sections = sorted((base / "sections").glob("*.html"))
    styles = sorted((base / "styles").glob("*.css"))
    if not sections or not styles:
        raise ValueError("The guide needs chapter files and shared styles.")
    chapters = "\n".join(path.read_text(encoding="utf-8") for path in sections)
    chapters = DIAGRAM.sub(
        lambda match: (base / "diagrams" / f"{match[1]}.svg").read_text(encoding="utf-8"),
        chapters,
    )
    contents = inspect(chapters, repository)
    if not contents.headings:
        raise ValueError("Each chapter needs a heading with a section id.")
    toc = (
        "<ol>\n"
        + "\n".join(
            f'<li><a href="#{escape(key, quote=True)}">{escape(title)}</a></li>'
            for key, title in contents.headings
        )
        + "\n</ol>"
    )
    template = (base / "template.html").read_text(encoding="utf-8")
    for token in ("{{styles}}", "{{contents}}", "{{chapters}}"):
        if token not in template:
            raise ValueError(f"Missing template field: {token}")
    result = (
        template.replace(
            "{{styles}}",
            "\n".join(path.read_text(encoding="utf-8") for path in styles),
        )
        .replace("{{contents}}", toc)
        .replace("{{chapters}}", chapters)
    )
    if re.search(r"\{\{[a-z-]+(?::[^}]+)?\}\}", result):
        raise ValueError("An unresolved template field remains in the guide.")
    inspect(result, repository)
    return result.rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Check that main.html matches its sources."
    )
    args = parser.parse_args()
    try:
        document = build()
        output = BASE / "main.html"
        if args.check:
            if not output.exists() or output.read_text(encoding="utf-8") != document:
                raise ValueError("Run python docs/technical-documentation/build.py.")
            print("Technical guide sources, links, and generated HTML match.")
        else:
            with output.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(document)
            print("Built docs/technical-documentation/main.html.")
    except (OSError, ValueError) as error:
        print(f"Documentation build failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
