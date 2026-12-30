"""Paid transcription checks on labelled pages, run in the API image with `--live`."""

import argparse
import asyncio
import json
from contextlib import closing
from pathlib import Path

from bs4 import BeautifulSoup

from knowledge_assistant.clients.llm import Refused
from knowledge_assistant.documents.conversion import to_pdf
from knowledge_assistant.indexing.ocr import split_pages, transcribe
from knowledge_assistant.indexing.page_record import record, unmarked
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.html import blocks
from knowledge_assistant.shared.table_grid import laid_out
from knowledge_assistant.shared.text import numeric_tokens, squash
from knowledge_assistant.usage.tracker import UsageTracker
from lineage_held import scored

CASES = Path(__file__).with_name("ocr_cases.json")
DOCUMENTS = Path(__file__).with_name("documents")


def _lines(text: str) -> list[str]:
    """Each block, a table's row holding every cell the HTML table model sets in it."""
    lines = [squash(str(tag)) for kind, tag in blocks(text) if kind != "row"]
    for table in BeautifulSoup(text, "html.parser").find_all("table"):
        rows: dict[int, list[str]] = {}
        for cell in laid_out(table):
            for row in cell.rows:
                rows.setdefault(row, []).append(str(cell.tag))
        lines += [squash(" ".join(cells)) for cells in rows.values()]
    return lines


def misses(case: dict, text: str) -> list[str]:
    """What the page's record lacks, misplaces or adds against the case, one sentence each."""
    flat = squash(text)
    lines = _lines(text)
    found = []
    try:
        record(text)
    except Refused as refused:
        found.append(f"Refused: {refused}")
    found += [
        f"Missing: {phrase}" for phrase in case.get("verbatim", []) if squash(phrase) not in flat
    ]
    found += [
        f"Not in one block: {items}"
        for items in case.get("together", [])
        if not any(all(squash(item) in line for item in items) for line in lines)
    ]
    positions = [flat.find(squash(phrase)) for phrase in case.get("ordered", [])]
    if -1 in positions or positions != sorted(positions):
        found.append(f"Not in reading order: {case['ordered']}")
    if "printed_numbers" in case:
        added = numeric_tokens(text) - numeric_tokens(" ".join(case["printed_numbers"]))
        if added:
            found.append(f"Numbers the page does not print: {sorted(added)}")
    return found


async def _no_progress(_: int) -> None:
    return None


async def transcript(case: dict, tracker: UsageTracker) -> str:
    """The case's page as indexing stores it, from the corpus file as the app converts it."""
    file = next(DOCUMENTS.rglob(case["document"]))
    pdf = await to_pdf(file.name, file.suffix.lstrip("."), file.read_bytes())
    with closing(await split_pages(pdf)) as pages:
        page = next(page for number, page in enumerate(pages, 1) if number == case["page"])
    held = (await transcribe([page], tracker, _no_progress))[0].record
    return unmarked(held)[0]


async def check(cases: list[dict], recorded: dict[str, str] | None) -> tuple[dict, dict]:
    with scored("ocr"):
        return await _checked(cases, recorded)


async def _checked(cases: list[dict], recorded: dict[str, str] | None) -> tuple[dict, dict]:
    tracker = UsageTracker()
    texts: dict[str, str] = {}
    results = []
    for case in cases:
        try:
            text = recorded[case["id"]] if recorded else await transcript(case, tracker)
        except Refused as refused:
            # A page whose every reading the entrance refuses fails its document, and its case.
            results.append({"id": case["id"], "misses": [f"Refused: {refused}"]})
            continue
        texts[case["id"]] = text
        results.append({"id": case["id"], "misses": misses(case, text)})
    wrong = [result for result in results if result["misses"]]
    report = {"cases": len(cases), "errors": len(wrong), "results": wrong}
    # Every answer refused on the way stays in the report, though a correction put it right.
    return report | {"refusals": tracker.refused, "usage": tracker.totals()}, texts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable transcription checks.")
    parser.add_argument("--case", action="append", default=[], help="Run only this case.")
    parser.add_argument("--record", type=Path, help="Write each page's transcript here.")
    parser.add_argument("--replay", type=Path, help="Score recorded transcripts without calls.")
    args = parser.parse_args()
    if not args.live and not args.replay:
        parser.error("Pass --live to run billable transcription checks, or --replay.")
    settings.llm_mode = "live"
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    cases = [case for case in cases if not args.case or case["id"] in args.case]
    recorded = json.loads(args.replay.read_text(encoding="utf-8")) if args.replay else None
    report, texts = asyncio.run(check(cases, recorded))
    if args.record:
        args.record.write_text(json.dumps(texts, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(bool(report["errors"]))


if __name__ == "__main__":
    main()
