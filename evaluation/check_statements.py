"""Paid statement split checks on labelled blocks, run in the API image with `--live`."""

import argparse
import asyncio
import json
from pathlib import Path

from bs4 import BeautifulSoup

from knowledge_assistant.clients.llm import Refused
from knowledge_assistant.indexing.statements import blocks, divide
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.html import printed, row_cells
from knowledge_assistant.usage.tracker import UsageTracker
from lineage_held import scored

CASES = Path(__file__).with_name("statement_cases.json")


def cell_text(case: dict) -> str:
    """The content of the table cell a case names by its row block and its place in that row."""
    row, at = case["cell"]
    tr = BeautifulSoup(blocks(case["text"])[row]["text"], "html.parser").tr
    return row_cells(tr)[at].decode_contents()


def asked(case: dict, statements: list[dict]) -> list[dict]:
    """The statements a case is about: those of the cell it names, else the passage's."""
    if "cell" not in case:
        return statements
    row, at = case["cell"]
    for statement in statements:
        if statement["block"] == row and str(at) in statement.get("parts", {}):
            held = statement["parts"][str(at)]
            return [{"label": label, "text": text, "leads": leads} for label, text, leads in held]
    return [{"label": "", "text": cell_text(case), "leads": False}]


def misses(case: dict, statements: list[dict]) -> list[str]:
    """Where the split differs from the case's statements and lead-ins, read without markup."""
    said = asked(case, statements)
    got = [[s["label"], printed(s["text"])] for s in said]
    want = [[label, printed(text)] for label, text in case["statements"]]
    found = [] if got == want else [f"Expected {want}, got {got}"]
    leads = [printed(s["text"]) for s in said if s["leads"]]
    if leads != case["leads"]:
        found.append(f"Expected lead-ins {case['leads']}, got {leads}")
    return found


async def _divided(case: dict, tracker: UsageTracker) -> list[dict] | Refused:
    """The case's statements, or the refusal indexing would fail its passage with."""
    try:
        return (await divide({"text": case["text"]}, tracker))[0]
    except Refused as refused:
        return refused


async def check_cases(cases: list[dict]) -> dict:
    with scored("statements"):
        return await _checked_cases(cases)


async def _checked_cases(cases: list[dict]) -> dict:
    trackers = [UsageTracker() for _ in cases]
    held = await asyncio.gather(*map(_divided, cases, trackers))
    results = [
        {
            "id": case["id"],
            "misses": [f"Refused: {found}"] if isinstance(found, Refused) else misses(case, found),
        }
        for case, found in zip(cases, held, strict=True)
    ]
    wrong = [result for result in results if result["misses"]]
    # Every answer refused on the way stays in the report, though a correction put it right.
    refusals = {c["id"]: t.refused for c, t in zip(cases, trackers, strict=True) if t.refused}
    usage = [tracker.totals() for tracker in trackers]
    total = {key: round(sum(each[key] for each in usage), 6) for key in usage[0]} if usage else {}
    return {"cases": len(cases), "errors": len(wrong), "results": wrong, "refusals": refusals} | {
        "usage": total
    }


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
