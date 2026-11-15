# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "python-docx==1.2.0", "python-pptx==1.0.2", "openpyxl==3.1.5",
#     "fpdf2==2.8.9", "pypdf==6.20.0",
# ]
# ///
"""Checks generated corpus formats, page boundaries, and golden-source references.

Run after generation: uv run evaluation/check_documents.py
"""

import argparse
import json
from pathlib import Path

from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
from pypdf import PdfReader

from build_documents import DOCUMENTS, OUT, SYNTHETIC, parse


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--converted-dir", type=Path, help="also check Gotenberg PDF page mappings")
    args = parser.parse_args()
    assert len(DOCUMENTS) == 7
    assert {str(path.relative_to(OUT)).replace("\\", "/") for path in OUT.rglob("*.*")} == {
        name for name, _, _ in DOCUMENTS
    }
    pages = {}
    for name, source, _ in DOCUMENTS:
        path = OUT / name
        expected = len(parse(source))
        assert path.is_file(), path
        assert "Kebijakan" not in source and "Karyawan" not in source, path
        if path.suffix == ".pdf":
            document = PdfReader(path)
            assert len(document.pages) == expected, path
            assert all(SYNTHETIC in page.extract_text() for page in document.pages), path
        elif path.suffix == ".docx":
            document = Document(path)
            assert SYNTHETIC in document.sections[0].footer.paragraphs[0].text, path
            assert len(document.element.xpath('.//w:br[@w:type="page"]')) + 1 == expected, path
            if path.stem == "Remote Work Policy":
                text = " ".join(paragraph.text for paragraph in document.paragraphs)
                assert "2 days per week" in text and "IDR 200,000" in text
        elif path.suffix == ".pptx":
            deck = Presentation(path)
            assert len(deck.slides) == expected, path
            assert all(
                any(SYNTHETIC in shape.text for shape in slide.shapes if shape.has_text_frame)
                for slide in deck.slides
            ), path
        else:
            book = load_workbook(path)
            assert len(book.worksheets) == expected, path
            for sheet in book:
                assert sheet.tables and sheet.print_area, path
                assert all(cell.font.color.rgb.endswith("172554") for cell in sheet[1]), path
                assert sheet.page_setup.fitToWidth == sheet.page_setup.fitToHeight == 1
                assert any(row[0] == SYNTHETIC for row in sheet.values), path
        pages[path.name] = expected
        if args.converted_dir and path.suffix != ".pdf":
            converted = args.converted_dir / path.with_suffix(".pdf").name
            assert len(PdfReader(converted).pages) == expected, converted

    check_golden(pages)
    print(f"Verified {len(pages)} documents, {sum(pages.values())} source pages, 39 questions.")


def check_golden(pages: dict[str, int]) -> None:
    root = Path(__file__).parent
    questions = [json.loads(line) for line in (root / "golden.jsonl").read_text().splitlines()]
    assert len(questions) == 39
    assert any("Berapa" in question["question"] for question in questions)
    for question in questions:
        for source in question.get("sources", []):
            assert 1 <= source["page"] <= pages[source["document"]], question["id"]
    knowledge = json.loads((root / "kg_golden.json").read_text())
    for fact in knowledge["facts"]:
        assert 1 <= fact["page"] <= pages[fact["document"]], fact
    visuals = json.loads((root / "visualization_cases.json").read_text())
    assert len({case["id"] for case in visuals}) == len(visuals)
    for case in visuals:
        assert case["space"] in {"finance", "hr", "marketing"} and case["question"].strip()
        assert isinstance(case["visual"], bool) and isinstance(case["terms"], list)
        for source in case["sources"]:
            assert 1 <= source["page"] <= pages[source["document"]], case["id"]


if __name__ == "__main__":
    main()
