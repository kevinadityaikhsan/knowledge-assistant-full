# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx==0.28.1", "pypdf==6.20.0"]
# ///
"""Checks public source checksums, file limits, page counts and evaluation references."""

import hashlib
import json
import zipfile
from pathlib import Path

from pypdf import PdfReader

from corpus import MANIFEST, ROOT, source_path


def main() -> None:
    pages = {}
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
    assert {path.resolve() for path in (ROOT / "documents").rglob("*.*")} == expected
    golden = [
        json.loads(line)
        for line in (ROOT / "golden.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    visual = json.loads((ROOT / "visualization_cases.json").read_text(encoding="utf-8"))
    graph = json.loads((ROOT / "kg_golden.json").read_text(encoding="utf-8"))
    for case in [*golden, *visual, *graph["facts"]]:
        assert case["space"] in MANIFEST["spaces"], case
        sources = case.get("sources", [case] if "document" in case else [])
        for source in sources + case.get("optional_sources", []):
            assert 1 <= source["page"] <= pages[source["document"]], source
    assert len({case["id"] for case in golden}) == len(golden)
    print(f"Checked {len(expected)} public documents and {len(golden)} answer cases.")


if __name__ == "__main__":
    main()
