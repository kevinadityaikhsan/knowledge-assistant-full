# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx==0.28.1", "pypdf==6.20.0"]
# ///
"""Checks public source checksums, file limits, page counts and evaluation references."""

import hashlib
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from pypdf import PdfReader

from corpus import MANIFEST, ROOT, source_path

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
RELATIONSHIP = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def spreadsheet_cells(path: Path, source: dict) -> None:
    """Checks worksheet/page mapping and cached source values for a spreadsheet answer key."""
    with zipfile.ZipFile(path) as archive:
        sheets = ElementTree.fromstring(archive.read("xl/workbook.xml")).findall(
            "m:sheets/m:sheet", NS
        )
        sheet = sheets[source["page"] - 1]
        assert sheet.attrib["name"] == source["sheet"], source
        relations = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        target = next(
            r.attrib["Target"] for r in relations if r.attrib["Id"] == sheet.attrib[RELATIONSHIP]
        )
        name = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
        strings = [
            "".join(item.itertext())
            for item in ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
        ]
        cells = {}
        for cell in ElementTree.fromstring(archive.read(name)).findall("m:sheetData/m:row/m:c", NS):
            value = cell.findtext("m:v", namespaces=NS)
            if value is not None:
                cells[cell.attrib["r"]] = (
                    strings[int(value)] if cell.get("t") == "s" else float(value)
                )
        for coordinate, expected in source["cells"].items():
            assert cells[coordinate] == expected, (source["sheet"], coordinate, expected)


def outline_cases(documents: set[Path], pages: dict[str, int]) -> int:
    """Checks that each outline case names a corpus document and parents listed before them."""
    cases = json.loads((ROOT / "outline_cases.json").read_text(encoding="utf-8"))["cases"]
    for case in cases:
        if "path" in case:
            path = (ROOT / "documents" / case["path"]).resolve()
            assert path in documents, case["id"]
            assert all(1 <= page <= pages[path.name] for page in case["contents_pages"]), case["id"]
        listed: list[str] = []
        for heading, parent in case["required"]:
            options = parent if isinstance(parent, list) else [parent]
            assert all(option is None or option in listed for option in options), heading
            listed.append(heading)
    assert len({case["id"] for case in cases}) == len(cases)
    return len(cases)


def main() -> None:
    pages = {}
    paths = {}
    expected = set()
    for document in MANIFEST["documents"]:
        path = source_path(document)
        expected.add(path)
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == document["sha256"], path
        assert len(data) == document["bytes"] <= 20 * 1024 * 1024, path
        assert 0 < document["pages"] <= 100, path
        assert Path(document["path"]).parts[0] in MANIFEST["spaces"], path
        assert document["url"].startswith("https://") and document["license_url"], path
        if path.suffix == ".pdf":
            assert len(PdfReader(path).pages) == document["pages"], path
        else:
            with zipfile.ZipFile(path) as archive:
                assert "[Content_Types].xml" in archive.namelist(), path
        pages[path.name] = document["pages"]
        paths[path.name] = path
    assert {path.resolve() for path in (ROOT / "documents").rglob("*.*")} == expected
    golden = [
        json.loads(line)
        for line in (ROOT / "golden.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    visual = json.loads((ROOT / "visual_answers.json").read_text(encoding="utf-8"))["cases"]
    asked = [case["id"] for case in visual]
    # A follow-up is asked in the chat of a case that comes before it.
    assert all(
        asked.index(case["after"]) < asked.index(case["id"]) for case in visual if "after" in case
    )
    graph = json.loads((ROOT / "kg_golden.json").read_text(encoding="utf-8"))
    for case in [*golden, *visual, *graph["facts"]]:
        assert case["space"] in MANIFEST["spaces"], case
        sources = case.get("sources", [case] if "document" in case else [])
        for source in sources + case.get("optional_sources", []):
            assert 1 <= source["page"] <= pages[source["document"]], source
            if "cells" in source:
                spreadsheet_cells(paths[source["document"]], source)
    assert len({case["id"] for case in golden}) == len(golden) and len(set(asked)) == len(asked)
    outlines = outline_cases(expected, pages)
    print(
        f"Checked {len(expected)} public documents, {len(golden)} answer cases"
        f" and {outlines} outline cases."
    )


if __name__ == "__main__":
    main()
