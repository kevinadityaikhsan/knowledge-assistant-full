"""Paid checks of Jev's decisions and the conflict judge on labeled cases, run in the API image."""

import argparse
import asyncio
import json
import time
from pathlib import Path

from corpus import MANIFEST
from knowledge_assistant.chat.analysis import ASKED, as_written, decision_analysis, decision_context
from knowledge_assistant.decisions import decide
from knowledge_assistant.indexing.conflicts import review
from knowledge_assistant.indexing.resolve import judge_merges
from knowledge_assistant.knowledge.identity import identity_keys
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker


async def routing(sets: dict[str, list[dict]], tracker: UsageTracker) -> dict:
    """Each case is scored on the decision its set is named after, with every question asked."""
    results = []
    for name, cases in sets.items():
        for case in cases:
            state = {
                "space_names": MANIFEST["spaces"],
                "history": [],
                "memory": "",
                "document_names": [],
            } | case
            started = time.perf_counter()
            result = await decide.ainvoke(
                {"model": "decide", "state": decision_context(state), "questions": ASKED},
                config={"callbacks": [tracker]},
            )
            analysis = decision_analysis(result, state)
            if name == "stands_alone":
                actual = as_written(result)
            else:
                actual = None if analysis is None else getattr(analysis, name)
            results.append(
                {
                    "id": case["id"],
                    "decision": name,
                    "expected": case["expected"],
                    "actual": actual,
                    "fallback": analysis is None,
                    "ok": actual == case["expected"],
                    "milliseconds": round((time.perf_counter() - started) * 1000),
                    "answers": {key: answer.model_dump() for key, answer in result.answers.items()},
                }
            )
    return {
        "cases": len(results),
        "fallbacks": sum(result["fallback"] for result in results),
        "errors": sum(not result["ok"] for result in results),
        "results": results,
    }


def entity(name: str, aliases: list[str], kind: str) -> dict:
    """A name as indexing holds it, with the identity keys its names give."""
    return {
        "name": name,
        "type": kind,
        "aliases": aliases,
        "keys": sorted(identity_keys([name, *aliases])),
    }


async def merge(cases: list[dict], tracker: UsageTracker) -> dict:
    pairs = [
        (
            entity(case["first"], case.get("first_aliases", []), case["type"]),
            entity(case["second"], case.get("second_aliases", []), case["type"]),
        )
        for case in cases
    ]
    verdicts = await judge_merges(pairs, tracker)
    wrong = [
        {**case, "actual": verdict}
        for case, verdict in zip(cases, verdicts, strict=True)
        if verdict != case["same"]
    ]
    return {"cases": len(pairs), "errors": len(wrong), "results": wrong}


async def conflict_review(cases: list[dict], tracker: UsageTracker) -> dict:
    """The pairs judged in one call, as indexing judges them, each scored on contradicting."""
    pairs = [
        {
            "id": case["id"],
            "entity": {"name": case["entity"]},
            "first": {"statement": case["a"]["statement"]},
            "first_source": {"filename": case["a"]["filename"]},
            "second": {"statement": case["b"]["statement"]},
            "second_source": {"filename": case["b"]["filename"]},
        }
        for case in cases
    ]
    found = {pair["id"]: pair["explanation"] for pair in await review(pairs, tracker)}
    wrong = [
        {"id": case["id"], "expected": case["contradict"], "explanation": found.get(case["id"])}
        for case in cases
        if (case["id"] in found) != case["contradict"]
    ]
    return {"cases": len(cases), "errors": len(wrong), "results": wrong}


async def check(chosen: str, decisions: list[str]) -> dict:
    cases = json.loads(Path(__file__).with_name("decision_cases.json").read_text(encoding="utf-8"))
    tracker = UsageTracker()
    if chosen == "merge":
        report = await merge(cases["merge"], tracker)
    elif chosen == "conflicts":
        report = await conflict_review(cases["conflicts"], tracker)
    else:
        sets = {name: cases[name] for name in decisions or ASKED}
        report = await routing(sets, tracker)
    return report | {"usage": tracker.totals()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable decision checks.")
    parser.add_argument(
        "--set", choices=("routing", "merge", "conflicts"), required=True, help="Sets to check."
    )
    parser.add_argument(
        "--decision", action="append", default=[], choices=list(ASKED), help="Routing set to check."
    )
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable decision checks.")
    settings.llm_mode = "live"
    report = asyncio.run(check(args.set, args.decision))
    print(json.dumps(report, indent=2))
    raise SystemExit(bool(report["errors"]))


if __name__ == "__main__":
    main()
