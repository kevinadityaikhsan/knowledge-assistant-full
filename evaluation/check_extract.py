"""Paid extraction checks on labelled passages, run in the API image with `--live`."""

import argparse
import asyncio
import json
import re
from pathlib import Path

from knowledge_assistant.indexing.extract import Extraction, check, extract
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker

CASES = Path(__file__).with_name("extract_cases.json")


def _holds(names: list[str], spellings: list[str]) -> bool:
    return any(spelling in name for name in names for spelling in spellings)


def _says(stated: list[str], rule: str) -> bool:
    return any(re.search(rule, statement) for statement in stated)


def misses(case: dict, extraction: Extraction) -> list[str]:
    """What the passage's checked extraction lacks or adds against the case, one sentence each."""
    chunk = {"id": case["id"], "text": case["passage"]}
    about = f"{case['title']} {case['description']}"
    mentions, facts, _ = check(chunk, extraction, case["description"], case.get("previous", ""))
    names = [" | ".join([m["name"], *m["aliases"]]).casefold() for m in mentions]
    stated = [f"{fact['statement']} {fact['condition'] or ''}".casefold() for fact in facts]
    found = [f"Not named by a fact: {group}" for group in case["named"] if not _holds(names, group)]
    found += [f"Not stated: {rule}" for rule in case.get("states", []) if not _says(stated, rule)]
    found += [f"Stated: {rule}" for rule in case.get("never_states", []) if _says(stated, rule)]
    found += [
        f"Named: {m['name']}"
        for m in mentions
        if any(text in m["name"].casefold() for text in case["never_named"])
    ]
    found += [
        f"A list named as one entity: {m['name']}"
        for m in mentions
        if any(text in m["name"].casefold() for text in case["joined"])
    ]
    # A party the passage never names comes from the description, and one party holds a duty.
    passage, described = case["passage"].casefold(), about.casefold()
    addressed = [m["name"] for m in mentions if m["name"].casefold() not in passage]
    addressed = [name for name in addressed if name.casefold() in described]
    if len(addressed) > 1:
        found.append(f"Several parties addressed: {', '.join(addressed)}")
    if case.get("no_facts") and facts:
        found.append(f"Facts from a passage that states none: {len(facts)}")
    return found


async def _no_progress(_: int) -> None:
    return None


async def check_cases(cases: list[dict], recorded: dict[str, dict] | None) -> tuple[dict, dict]:
    tracker = UsageTracker()
    outputs = {}
    for case in cases:
        if recorded:
            outputs[case["id"]] = Extraction.model_validate(recorded[case["id"]])
            continue
        chunk = {"id": case["id"], "text": case["passage"], "section": case["section"]}
        # The passages beside a case's own are read with their pages, so they are not asked for.
        before, after = (
            {"text": case.get(beside, ""), "section": None, "kind": "rows"}
            for beside in ("previous", "next")
        )
        context = {"title": case["title"], "description": case["description"]}
        outputs[case["id"]] = (
            await extract([before, chunk, after], context, tracker, _no_progress)
        )[1]
    results = [{"id": case["id"], "misses": misses(case, outputs[case["id"]])} for case in cases]
    wrong = [result for result in results if result["misses"]]
    report = {"cases": len(cases), "errors": len(wrong), "results": wrong}
    return report | {"usage": tracker.totals()}, {k: v.model_dump() for k, v in outputs.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable extraction checks.")
    parser.add_argument("--case", action="append", default=[], help="Run only this case.")
    parser.add_argument("--record", type=Path, help="Write each passage's extraction here.")
    parser.add_argument("--replay", type=Path, help="Score recorded extractions without calls.")
    args = parser.parse_args()
    if not args.live and not args.replay:
        parser.error("Pass --live to run billable extraction checks, or --replay.")
    settings.llm_mode = "live"
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    cases = [case for case in cases if not args.case or case["id"] in args.case]
    recorded = json.loads(args.replay.read_text(encoding="utf-8")) if args.replay else None
    report, outputs = asyncio.run(check_cases(cases, recorded))
    if args.record:
        args.record.write_text(json.dumps(outputs, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(bool(report["errors"]))


if __name__ == "__main__":
    main()
