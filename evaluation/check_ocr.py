"""Paid transcription checks on labelled pages, run in the API image with `--live`."""

import argparse
import asyncio
import json
from contextlib import closing
from pathlib import Path

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.indexing.ocr import split_pages, transcribe
from knowledge_assistant.knowledge.identity import numeric_tokens, squash
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker

CASES = Path(__file__).with_name("ocr_cases.json")


def _items(text: str) -> list[str]:
    """The transcript's lines, an indented line joined to the list item it continues in Markdown."""
    items: list[str] = []
    for line in text.splitlines():
        if items and line[:1] in (" ", "\t") and line.strip():
            items[-1] += " " + line.strip()
        else:
            items.append(line)
    return items


def misses(case: dict, text: str) -> list[str]:
    """What the page's transcript lacks, misplaces or adds against the case, one sentence each."""
    flat = squash(text)
    lines = [squash(item) for item in _items(text)]
    found = [
        f"Missing: {phrase}" for phrase in case.get("verbatim", []) if squash(phrase) not in flat
    ]
    found += [
        f"Not on one line: {items}"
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
    """The case's page as indexing transcribes it, from the PDF the app stores for the document."""
    document = await documents.find_one({"filename": case["document"], "status": "indexed"})
    if document is None:
        raise LookupError(f"{case['document']} is not indexed")
    with closing(split_pages(await storage.get_file(str(document["_id"]), "pdf"))) as pages:
        page = next(page for number, page in enumerate(pages, 1) if number == case["page"])
    return (await transcribe([page], tracker, _no_progress))[0]


async def check(cases: list[dict], recorded: dict[str, str] | None) -> tuple[dict, dict]:
    tracker = UsageTracker()
    texts = {}
    for case in cases:
        texts[case["id"]] = recorded[case["id"]] if recorded else await transcript(case, tracker)
    results = [{"id": case["id"], "misses": misses(case, texts[case["id"]])} for case in cases]
    wrong = [result for result in results if result["misses"]]
    report = {"cases": len(cases), "errors": len(wrong), "results": wrong}
    return report | {"usage": tracker.totals()}, texts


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
