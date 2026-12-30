"""Paid checks of which documents a request for documents finds, run in the API image."""

import argparse
import asyncio
import json
import time
from pathlib import Path

from bson import ObjectId
from langgraph.graph import END, START, StateGraph

from corpus import MANIFEST
from knowledge_assistant.chat.analysis import analyze_question
from knowledge_assistant.chat.finding import find_documents
from knowledge_assistant.chat.graph import ChatState
from knowledge_assistant.settings import settings
from knowledge_assistant.spaces.catalog import space_catalog
from knowledge_assistant.usage.tracker import UsageTracker

CASES = Path(__file__).with_name("finder_cases.json")
# How an item of the list opens, which tells a document described from one only related.
ITEM = "- **"


def scored(case: dict, described: list[str], related: list[str]) -> dict:
    """The documents a list leaves out, and those it should not describe."""
    missing = sorted(set(case["listed"]) - set(described))
    wrong = sorted(set(described) - set(case["listed"]) - set(case["allowed"]))
    return {"ok": not missing and not wrong, "missing": missing, "wrong": wrong, "related": related}


def finder() -> object:
    """The app's own analysis and document search, without a stored chat."""

    async def analyze(state: ChatState) -> dict:
        return {"analysis": await analyze_question(state)}

    builder = StateGraph(ChatState)
    builder.add_node(analyze)
    builder.add_node(find_documents)
    builder.add_edge(START, "analyze")
    builder.add_conditional_edges(
        "analyze",
        lambda state: "find_documents" if state["analysis"].intent == "documents" else END,
        ["find_documents", END],
    )
    builder.add_edge("find_documents", END)
    return builder.compile()


async def check(cases: list[dict], names: list[str] | None = None) -> dict:
    """Each case asked over the named spaces, or over every one."""
    spaces = {key: entry["name"] for key, entry in (await space_catalog()).items()}
    chosen = {key: name for key, name in spaces.items() if names is None or name in names}
    graph, tracker, results = finder(), UsageTracker(), []
    for case in cases:
        state = {
            "question": case["question"],
            "memory": "",
            "history": case.get("history", []),
            "space_ids": list(chosen),
            "space_names": spaces,
            "chatroom_id": str(ObjectId()),
        }
        started = time.perf_counter()
        found = await graph.ainvoke(state, config={"callbacks": [tracker]})
        files = [source["filename"] for source in found.get("sources", [])]
        count = sum(line.startswith(ITEM) for line in found.get("answer", "").splitlines())
        results.append(
            {
                "id": case["id"],
                "intent": found["analysis"].intent,
                "topic": found["analysis"].topic,
                **scored(case, files[:count], files[count:]),
                "seconds": round(time.perf_counter() - started, 1),
                "answer": found.get("answer", ""),
            }
        )
    for result in results:
        result["ok"] &= result["intent"] == "documents"
    return {
        "right": sum(result["ok"] for result in results),
        "cases": len(results),
        "refusals": tracker.refused,
        "usage": tracker.totals(),
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable answers.")
    parser.add_argument("--case", action="append", default=[], help="Only this case id.")
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable answers.")
    settings.llm_mode = "live"
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    chosen = [case for case in cases if not args.case or case["id"] in args.case]
    report = asyncio.run(check(chosen, list(MANIFEST["spaces"].values())))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
