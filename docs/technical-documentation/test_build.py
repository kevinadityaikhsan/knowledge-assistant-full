"""Validate documentation links, portability, and source assembly failures."""

import tempfile
import unittest
from pathlib import Path

from build import build, inspect


class DocumentTests(unittest.TestCase):
    def test_duplicate_identifiers_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Duplicate HTML id"):
            inspect('<h2 id="flow">Flow</h2><p id="flow">Duplicate</p>')

    def test_broken_section_links_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unknown section links"):
            inspect('<a href="#missing">Missing chapter</a>')

    def test_source_references_must_exist_inside_the_repository(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "Unknown repository source"):
                inspect('<a data-source="missing.py">Source</a>', root)
            with self.assertRaisesRegex(ValueError, "Unknown repository source"):
                inspect('<a data-source="../outside.py">Source</a>', root)

    def test_private_files_cannot_be_source_references(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text("EXAMPLE=private", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Private files"):
                inspect('<a data-source=".env">Source</a>', root)

    def test_scripts_and_external_stylesheets_are_rejected(self) -> None:
        for markup in (
            '<script src="https://example.com/script.js"></script>',
            '<link rel="stylesheet" href="styles.css">',
            '<img src="diagram.svg" alt="External diagram">',
        ):
            with self.subTest(markup=markup), self.assertRaises(ValueError):
                inspect(markup)

    def test_missing_diagrams_fail_the_build(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "sections").mkdir()
            (root / "styles").mkdir()
            (root / "sections/01.html").write_text(
                '<h2 id="flow">Flow</h2>{{diagram:missing}}', encoding="utf-8"
            )
            (root / "styles/base.css").write_text("body {}", encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                build(root, root)


if __name__ == "__main__":
    unittest.main()
