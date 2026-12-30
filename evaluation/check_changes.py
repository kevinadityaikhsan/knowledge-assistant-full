"""Paid version comparison checks on labelled page pairs, run in the API image with `--live`."""

import argparse
import asyncio
import json
import re
from pathlib import Path

from knowledge_assistant.indexing.changes import compare
from knowledge_assistant.indexing.chunking import chunk_pages
from knowledge_assistant.indexing.page_breaks import continued
from knowledge_assistant.indexing.statements import divide, earlier_blocks
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker
from lineage_held import scored

CASES = Path(__file__).with_name("change_cases.json")


def _shows(item: dict, change: dict) -> bool:
    """The item cites the change's words in each version that has them, and no words it excludes."""
    # A side wider than its change, as a whole row for one of its cells, holds words of another.
    wider = change.get("excludes")
    return all(
        re.search(change[side], item[side] or "")
        and not (wider and re.search(wider, item[side] or ""))
        for side in ("before", "after")
        if side in change
    )


def _says(summary: str, change: dict) -> bool:
    """The summary holds what the change must say and nothing it must not."""
    wrong = change.get("never_says")
    return bool(re.search(change.get("says", ""), summary, re.I)) and not (
        wrong and re.search(wrong, summary, re.I)
    )


def misses(case: dict, items: list[dict]) -> list[str]:
    """What a comparison's changes lack, add or misstate against the case, one sentence each."""
    found = []
    for change in case["changes"]:
        shown = [item for item in items if _shows(item, change)]
        if not shown:
            found.append(f"Not found: {change}")
        elif not any(_says(item["summary"], change) for item in shown):
            found.append(f"Misstated: {shown[0]['summary']}")
    if case["whole"]:
        found += [
            f"Not a change: {item['summary']}"
            for item in items
            if not any(_shows(item, change) for change in case["changes"])
        ]
    summaries = " ".join(item["summary"] for item in items)
    if items and not re.search(case["reads"], summaries, re.I):
        found.append(f"In another language: {summaries}")
    return found


async def _split(pages: list[str], tracker: UsageTracker, earlier: list[dict]) -> list[dict]:
    """The pages' passages with their statements, as indexing holds them."""
    cut = chunk_pages(*await continued(pages, tracker))
    chunks = [{**chunk, "seq": n} for n, chunk in enumerate(cut)]
    known = earlier_blocks(earlier)
    held = await asyncio.gather(*(divide(chunk, tracker, known) for chunk in chunks))
    return [{**c, "statements": json.dumps(s)} for c, (s, _) in zip(chunks, held, strict=True)]


async def _compared(case: dict, tracker: UsageTracker) -> list[dict]:
    old = await _split(case["previous"], tracker, [])
    return (await compare(old, await _split(case["new"], tracker, old), tracker))[0]


async def check_cases(cases: list[dict]) -> dict:
    with scored("changes"):
        return await _checked_cases(cases)


async def _checked_cases(cases: list[dict]) -> dict:
    tracker = UsageTracker()
    items = await asyncio.gather(*(_compared(case, tracker) for case in cases))
    results = [
        {"id": case["id"], "misses": misses(case, listed), "changes": listed}
        for case, listed in zip(cases, items, strict=True)
    ]
    wrong = [result for result in results if result["misses"]]
    report = {"cases": len(cases), "errors": len(wrong), "results": wrong}
    # Every answer refused on the way stays in the report, though a correction put it right.
    return report | {"refusals": tracker.refused, "usage": tracker.totals()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable comparison checks.")
    parser.add_argument("--case", action="append", default=[], help="Run only this case.")
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable comparison checks.")
    settings.llm_mode = "live"
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    cases = [case for case in cases if not args.case or case["id"] in args.case]
    report = asyncio.run(check_cases(cases))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(bool(report["errors"]))


if __name__ == "__main__":
    main()
