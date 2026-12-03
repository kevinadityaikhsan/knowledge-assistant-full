"""Paid outline checks on hand-made outlines, run in the API image with `--live`."""

import argparse
import asyncio
import io
import json
import re
import time
from pathlib import Path

from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parent


def key(text: str) -> str:
    """Heading text without markup, a leading section number, punctuation or case."""
    text = " ".join(re.sub(r"[#*_`]", " ", text).split()).lower()
    text = re.sub(r"^\d+(\.\d+)*\.?\s+", "", text)
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def same(found: str, listed: str, close: bool = False) -> bool:
    """Equal keys, or when close, one key starting the other and keeping most of its text."""
    short, long = sorted((key(found), key(listed)), key=len)
    if not close:
        return short == long
    return len(short) >= 12 and long.startswith(short) and len(short) >= 0.7 * len(long)


def headings(paths: list[list[str]]) -> list[list[str]]:
    """Every heading's path once, in reading order, from the sections' heading paths."""
    found: list[list[str]] = []
    for path in paths:
        for depth in range(1, len(path) + 1):
            if path[:depth] not in found:
                found.append(path[:depth])
    return found


def _label(name: str, case: dict, start: int) -> tuple[str, int | None]:
    """A found heading's role: title, a required heading from `start` on, optional, or neither."""
    required = case["required"]
    for close in (False, True):
        if any(same(name, title, close) for title in case["title"]):
            return "title", None
        listed = range(start, len(required))
        hit = next((k for k in listed if same(name, required[k][0], close)), None)
        if hit is not None:
            return "required", hit
        if any(same(name, other, close) for other in case["optional"]):
            return "optional", None
    return ("false" if case["complete"] else "unlisted"), None


def _parent_ok(path: list[str], expected: str | list | None, titles: set[str]) -> bool:
    """A heading found as the document's title counts as no parent."""
    parent = next((name for name in reversed(path[:-1]) if name not in titles), None)
    options = expected if isinstance(expected, list) else [expected]
    return any(
        parent is None if option is None else parent is not None and same(parent, option)
        for option in options
    )


def score(paths: list[list[str]], emptied: list[int], case: dict) -> dict:
    """The sections' headings and the pages the outline left empty, compared with the case."""
    required = case["required"]
    found = headings(paths)
    labels: list[str] = []
    matched: dict[int, int] = {}
    for n, path in enumerate(found):
        kind, hit = _label(path[-1], case, max(matched.values(), default=-1) + 1)
        labels.append(kind)
        if hit is not None:
            matched[n] = hit
    titles = {path[-1] for path, kind in zip(found, labels, strict=True) if kind == "title"}
    return {
        "found": f"{len(matched)}/{len(required)}",
        "missed": [name for k, (name, _) in enumerate(required) if k not in matched.values()],
        "false": [path[-1] for path, kind in zip(found, labels, strict=True) if kind == "false"],
        "wrong_parents": [
            " › ".join(found[n])
            for n, k in matched.items()
            if not _parent_ok(found[n], required[k][1], titles)
        ],
        "unlisted": labels.count("unlisted"),
        "contents": {"expected": case["contents_pages"], "found": emptied},
    }


def passed(result: dict) -> bool:
    contents = result["contents"]
    wrong = result["missed"] or result["false"] or result["wrong_parents"]
    return not wrong and contents["expected"] == contents["found"]


def blank_pdf(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


async def check() -> dict:
    # The API package exists only in the API image, so offline tests import this module without it.
    from knowledge_assistant.documents.conversion import to_pdf
    from knowledge_assistant.indexing.ocr import split_pages, transcribe
    from knowledge_assistant.indexing.outline import outline
    from knowledge_assistant.indexing.structure import bodies, document_passages
    from knowledge_assistant.usage.tracker import UsageTracker

    async def progress(_: int) -> None:
        return None

    cases = json.loads((ROOT / "outline_cases.json").read_text(encoding="utf-8"))["cases"]
    tracker = UsageTracker()
    results = []
    for case in cases:
        started = time.perf_counter()
        if "path" in case:
            name = Path(case["path"]).name
            data = (ROOT / "documents" / case["path"]).read_bytes()
            pdf = await to_pdf(name, Path(name).suffix.lstrip(".").lower(), data)
            pages = await transcribe(split_pages(pdf), tracker, progress)
        else:
            name, pages = case["id"], case["pages"]
            pdf = blank_pdf(len(pages))
        texts = bodies(pages)
        marked, rejected = await outline(name, texts, pdf, tracker)
        found, _ = document_passages(marked)
        emptied = [
            n
            for n, (text, kept) in enumerate(zip(texts, marked, strict=True), start=1)
            if text.strip() and not kept.strip()
        ]
        result = score([section.path for section in found], emptied, case)
        results.append(
            {"id": case["id"], **result, "rejected": dict(rejected)}
            | {"seconds": round(time.perf_counter() - started, 1)}
        )
    return {
        "cases": len(results),
        "failed": [result["id"] for result in results if not passed(result)],
        "usage": tracker.totals(),
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable OCR and outline calls.")
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable OCR and outline calls.")
    from knowledge_assistant.settings import settings

    settings.llm_mode = "live"
    report = asyncio.run(check())
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(bool(report["failed"]))


if __name__ == "__main__":
    main()
