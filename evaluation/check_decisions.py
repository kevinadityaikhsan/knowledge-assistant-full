"""Check Jev decisions against labeled English/Indonesian cases through LiteLLM.

Run in the API image with evaluation mounted at /evaluation:
    python /evaluation/check_decisions.py --live
This command consumes TypeSafe credits, billed to the API's LiteLLM key, and does not call OpenAI.
"""

import argparse
import asyncio
import json
import time
from pathlib import Path

from knowledge_assistant.chat.analysis import QUESTIONS, decision_analysis, decision_context
from knowledge_assistant.clients.decisions import decide
from knowledge_assistant.indexing.resolve import judge_merges
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker

from corpus import MANIFEST


async def check() -> dict:
    cases = json.loads(Path(__file__).with_name("decision_cases.json").read_text(encoding="utf-8"))
    tracker = UsageTracker()
    results = []
    states = [
        {"space_names": MANIFEST["spaces"], "history": [], "memory": "", "document_names": []}
        | case
        for case in cases["chat"]
    ]
    # Every case builds its decision context before the first billable call.
    contexts = [decision_context(state) for state in states]
    for case, state, context in zip(cases["chat"], states, contexts, strict=True):
        started = time.perf_counter()
        result = await decide.ainvoke(
            {"model": "decide", "state": context, "questions": QUESTIONS},
            config={"callbacks": [tracker]},
        )
        analysis = decision_analysis(result, state)
        actual = analysis.model_dump() if analysis is not None else None
        errors = {
            key: {"expected": value, "actual": actual[key]}
            for key, value in case["expected"].items()
            if actual is not None and actual[key] != value
        }
        results.append(
            {
                "id": case["id"],
                "model": result.model,
                "fallback": analysis is None,
                "errors": errors,
                "milliseconds": round((time.perf_counter() - started) * 1000),
                "answers": {name: answer.model_dump() for name, answer in result.answers.items()},
            }
        )
    pairs = [
        (
            {"name": case["first"], "type": case["type"], "aliases": []},
            {"name": case["second"], "type": case["type"], "aliases": []},
        )
        for case in cases["merge"]
    ]
    verdicts = await judge_merges(pairs, tracker)
    merge_errors = [
        {**case, "actual": verdict}
        for case, verdict in zip(cases["merge"], verdicts, strict=True)
        if verdict != case["same"]
    ]
    return {
        "chat_cases": len(results),
        "accepted": sum(not result["fallback"] for result in results),
        "fallbacks": sum(result["fallback"] for result in results),
        "incorrect_accepted": sum(bool(result["errors"]) for result in results),
        "merge_cases": len(pairs),
        "merge_errors": merge_errors,
        "usage": tracker.totals(),
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable Jev decision checks.")
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable Jev decision checks.")
    settings.llm_mode = "live"
    report = asyncio.run(check())
    print(json.dumps(report, indent=2))
    raise SystemExit(bool(report["incorrect_accepted"] or report["merge_errors"]))


if __name__ == "__main__":
    main()
