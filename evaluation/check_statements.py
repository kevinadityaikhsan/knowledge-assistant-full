"""Paid statement split checks on labelled blocks, run in the API image with `--live`."""

import argparse
import asyncio
import json
from pathlib import Path

from knowledge_assistant.indexing.statements import divide
from knowledge_assistant.knowledge.identity import unmarked
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker

CASES = Path(__file__).with_name("statement_cases.json")


def misses(case: dict, statements: list[dict]) -> list[str]:
    """Where the split differs from the case's statements, read without spaces or markup."""
    got = [[s["label"], unmarked(s["text"])] for s in statements]
    want = [[label, unmarked(text)] for label, text in case["statements"]]
    return [] if got == want else [f"Expected {want}, got {got}"]


async def check_cases(cases: list[dict]) -> dict:
    tracker = UsageTracker()
    held = await asyncio.gather(*(divide({"text": case["text"]}, tracker) for case in cases))
    results = [
        {"id": case["id"], "misses": misses(case, statements)}
        for case, statements in zip(cases, held, strict=True)
    ]
    wrong = [result for result in results if result["misses"]]
    return {"cases": len(cases), "errors": len(wrong), "results": wrong, "usage": tracker.totals()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable split checks.")
    parser.add_argument("--case", action="append", default=[], help="Run only this case.")
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable split checks.")
    settings.llm_mode = "live"
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    cases = [case for case in cases if not args.case or case["id"] in args.case]
    report = asyncio.run(check_cases(cases))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(bool(report["errors"]))


if __name__ == "__main__":
    main()
