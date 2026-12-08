"""Paid visual-agent checks on labelled briefs, run in the API image with `--live`."""

import argparse
import asyncio
import json
import time
import traceback
from pathlib import Path

from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.settings import settings
from knowledge_assistant.tables.queries import TableSession
from knowledge_assistant.usage.tracker import UsageTracker
from knowledge_assistant.visualizations import datasets, surfaces, visual_agent

CASES = Path(__file__).with_name("visual_agent_cases.json")
PASSAGE = """MATCH (c:Chunk {filename: $filename})
WHERE c.page_start <= $page AND $page <= c.page_end AND c.text CONTAINS $contains
RETURN c.text AS text ORDER BY c.page_start, c.id LIMIT 1"""


def offered_ui(folder: Path) -> dict:
    """CopilotKit's guide, catalog and render tool as the web client offers them."""
    catalog = json.loads((folder / "visual-catalog.json").read_text(encoding="utf-8"))
    offer = json.loads((folder / "visual-offer.json").read_text(encoding="utf-8"))
    return {
        "guide": offer["guide"],
        "catalog": catalog,
        "catalog_id": catalog["catalogId"],
        "tool_parameters": offer["tool_parameters"],
    }


def form(operations: list[dict]) -> str:
    """The surface's main form, as the case labels name it."""
    nodes = surfaces.components(operations)
    kinds = [node.get("component") for node in nodes]
    charts = [node for node in nodes if node.get("component") == "Chart"]
    if "TextField" in kinds and "calc" in json.dumps(nodes):
        return "calculator"
    if "Flowchart" in kinds or "Svg" in kinds:
        return "flowchart"
    if len(charts) > 1:
        return "charts"
    if charts:
        chart = charts[0]
        kind = chart.get("chartType", "bar")
        if kind == "bar" and chart.get("stacked"):
            return "bar-stacked"
        if kind == "bar" and len(chart.get("series") or []) > 1:
            return "bar-grouped"
        return kind
    for name, label in (("Table", "table"), ("List", "list")):
        if name in kinds:
            return label
    return "figures"


class Recorded:
    """The model draw() asks for, or another chosen, keeping each reply and its usage."""

    def __init__(self, asked: tuple, chosen: dict, tracker: UsageTracker, replies: list) -> None:
        alias, *_ = asked[0]
        self.alias = chosen.get("alias") or alias
        self.options = {
            **asked[1],
            **({"reasoning_effort": chosen["effort"]} if chosen.get("effort") else {}),
        }
        self.tracker, self.replies = tracker, replies

    def bind_tools(self, *args: object, **kwargs: object) -> "Recorded":
        self.bound = chat_model(self.alias, **self.options).bind_tools(*args, **kwargs)
        return self

    async def ainvoke(self, messages: list) -> object:
        reply = await self.bound.ainvoke(messages, config={"callbacks": [self.tracker]})
        self.replies.append(reply)
        return reply


async def evidence(case: dict) -> tuple[dict, list[dict]]:
    """The case's query results from its real tables and its passages from the index."""
    offered = {}
    for alias, (filename, table) in case.get("tables", {}).items():
        document = await documents.find_one({"filename": filename, "status": "indexed"})
        card = next(c for c in document["tables"] if c["table"] == table)
        offered[alias] = (document, card)
    results: dict[str, dict] = {}
    sources: list[dict] = []
    session = TableSession(offered)
    try:
        for sql in case.get("queries", []):
            await session.query(sql, results, sources, {})
    finally:
        await session.close()
    for filename, page, contains in case.get("passages", []):
        found = await rows(PASSAGE, filename=filename, page=page, contains=contains)
        if not found:
            raise ValueError(f"{case['id']}: no passage on page {page} of {filename}.")
        sources.append({"text": found[0]["text"], "filename": filename})
    return results, sources


def refusals(replies: list, queries: dict, allowed: set[str], ui: dict) -> list[dict]:
    """Each refused reply's call and reason, checked again as draw() checked it."""
    found = []
    for reply in replies:
        call = next(iter([*reply.tool_calls, *reply.invalid_tool_calls]), None)
        try:
            if call is None:
                raise surfaces.SurfaceRefused("The visual agent wrote no call.")
            visual_agent._operations(call, ui, queries, allowed)
        except surfaces.SurfaceRefused as reason:
            found.append({"reason": str(reason), "arguments": call["args"] if call else None})
    return found


async def draw(
    case: dict,
    ui: dict,
    model: tuple[str, str | None],
    drawn: dict,
    tracker: UsageTracker,
    replies: list,
) -> dict:
    """One case drawn by the visual agent, with its form, attempts and refusals."""
    results, sources = await evidence(case)
    brief = {
        "point": case["point"],
        "queries": list(results),
        "sources": list(range(1, len(sources) + 1)),
    }
    visual_agent.chat_model = lambda *a, **k: Recorded((a, k), model, tracker, replies)
    current = drawn.get(case.get("follows"), {}).get("operations")
    report = {"id": case["id"], "set": case["set"], "expected": case["expected"]}
    try:
        made = await visual_agent.draw(
            brief, ui, results, sources, case["question"], case["language"], current
        )
        operations = made.activity["content"]["operations"]
        report |= {"status": "drawn", "form": form(operations), "shown": made.shown}
        report |= {"activity": made.activity, "operations": operations}
        # The drawn call's arguments keep a flowchart's graph, which its drawing no longer names.
        report["arguments"] = replies[-1].tool_calls[0]["args"] if replies[-1].tool_calls else None
    except surfaces.SurfaceRefused as reason:
        report |= {"status": "refused", "form": None, "reason": str(reason)}
    queries = datasets.with_turns({key: datasets.prepared(results[key]) for key in results})
    texts = [case["question"], *(s["text"] for s in sources)]
    allowed = surfaces.allowed_numbers(queries, texts)
    report["attempts"] = len(replies)
    report["refusals"] = refusals(replies, queries, allowed, ui)
    report["form_ok"] = report["form"] in case["expected"]
    return report


def chosen_cases(chosen: str, ids: list[str]) -> list[dict]:
    """The cases of one set, or all, narrowed to the ids given and the cases they follow."""
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    cases = [case for case in cases if chosen == "all" or case["set"] == chosen]
    wanted = set(ids) | {case.get("follows") for case in cases if case["id"] in ids}
    return [case for case in cases if not ids or case["id"] in wanted]


async def check(cases: list[dict], model: dict, repeat: int, ui: dict) -> dict:
    tracker = UsageTracker()
    runs = []
    for _ in range(repeat):
        drawn: dict[str, dict] = {}
        for case in cases:
            # A failed call is reported with its case, so one timeout leaves the others measured.
            replies: list = []
            started = time.perf_counter()
            try:
                report = await draw(case, ui, model, drawn, tracker, replies)
            except Exception as error:
                report = {"id": case["id"], "set": case["set"], "status": "error"}
                report |= {"reason": repr(error), "trace": traceback.format_exc(limit=-4)}
                report |= {"form": None, "form_ok": False, "attempts": len(replies)}
                report["replies"] = [
                    reply.tool_calls or reply.invalid_tool_calls for reply in replies
                ]
            report["seconds"] = round(time.perf_counter() - started, 1)
            drawn[case["id"]] = report
            runs.append(report)
    return {
        "cases": len(runs),
        "drawn": sum(run["status"] == "drawn" for run in runs),
        "errors": sum(run["status"] == "error" for run in runs),
        "first_surface": sum(run["status"] == "drawn" and run["attempts"] == 1 for run in runs),
        "expected_form": sum(run["form_ok"] for run in runs),
        "usage": tracker.totals(),
        "results": runs,
    }


async def dry(cases: list[dict]) -> list[dict]:
    """Each case's queries and passages as the visual agent would read them, without a model."""
    found = []
    for case in cases:
        results, sources = await evidence(case)
        queries = datasets.with_turns({key: datasets.prepared(results[key]) for key in results})
        views = {
            key: {"columns": [c["name"] for c in query["columns"]], "rows": len(query["rows"])}
            for key, query in queries.items()
        }
        found.append({"id": case["id"], "views": views, "passages": len(sources)})
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable visual-agent checks.")
    parser.add_argument("--set", default="development", help="development, test, regression or all")
    parser.add_argument("--alias", help="Another model alias than the one draw() uses.")
    parser.add_argument("--effort", help="Another reasoning effort than the one draw() uses.")
    parser.add_argument("--repeat", type=int, default=1, help="Runs of each case.")
    parser.add_argument("--ui", default="/web-tests", help="The web tests folder with the offer.")
    parser.add_argument("--case", action="append", default=[], help="Only this case id.")
    parser.add_argument("--dry", action="store_true", help="Read the cases' evidence only.")
    args = parser.parse_args()
    cases = chosen_cases(args.set, args.case)
    if args.dry:
        print(json.dumps(asyncio.run(dry(cases)), indent=1, ensure_ascii=False))
        return
    if not args.live:
        parser.error("Pass --live to run billable visual-agent checks.")
    settings.llm_mode = "live"
    model = {"alias": args.alias, "effort": args.effort}
    report = asyncio.run(check(cases, model, args.repeat, offered_ui(Path(args.ui))))
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
