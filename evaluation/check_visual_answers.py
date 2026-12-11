"""Paid checks of answers that may show a visual, run in the API image with `--live`."""

import argparse
import asyncio
import json
import time
import traceback
from pathlib import Path

import mlflow
from bson import ObjectId

import routes
from corpus import MANIFEST
from knowledge_assistant import tracing
from knowledge_assistant.chat import generation
from knowledge_assistant.chat import graph as chat_graph
from knowledge_assistant.chat.memory import context_message
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.settings import settings
from knowledge_assistant.spaces.catalog import space_catalog
from knowledge_assistant.visualizations import surfaces
from knowledge_assistant.visualizations.evidence import answer_for_review
from knowledge_assistant.visualizations.surfaces import SurfaceRefused

CASES = Path(__file__).with_name("visual_answers.json")
# Evaluation traces stay apart from the app's own, which the online judges score.
EXPERIMENT = "knowledge-assistant-evaluation"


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


def chosen_cases(chosen: str, ids: list[str]) -> list[dict]:
    """The cases of one set, narrowed to the ids given and the cases they follow."""
    cases = json.loads(CASES.read_text(encoding="utf-8"))[chosen]
    wanted = set(ids)
    for case in reversed(cases):
        if case["id"] in wanted and case.get("after"):
            wanted.add(case["after"])
    return [case for case in cases if not ids or case["id"] in wanted]


REFUSALS: list[dict] = []
DRAWS: list[dict] = []


def recording() -> None:
    """Each request the visual agent is given and each call it had refused, for the report."""
    operations, draw = generation.visual_agent._operations, generation.visual_agent.draw

    def refused(call: dict, *args: object) -> list[dict]:
        try:
            return operations(call, *args)
        except SurfaceRefused as reason:
            REFUSALS.append({"reason": str(reason), "arguments": call["args"]})
            raise

    async def drawn(
        brief: dict, ui: dict, results: dict, sources: list, question: str, *rest: object
    ) -> object:
        language, current = rest
        request = {"brief": brief, "results": results, "sources": sources}
        DRAWS.append(request | {"question": question, "language": language, "current": current})
        return await draw(brief, ui, results, sources, question, *rest)

    generation.visual_agent._operations = refused
    generation.visual_agent.draw = drawn


def answering_model(alias: str | None) -> None:
    """Answers written by another alias than the one the answer loop uses, if given."""
    if alias:
        generation.chat_model = lambda _, **options: chat_model(alias, **options)


async def answer(
    case: dict, space_ids: dict, ui: dict, before: dict | None, effort: str | None
) -> dict:
    """One question answered by the app's graph and traced, with its prose around the visual."""
    turns = before["turns"] if before else []
    chat_graph.recall = lambda *_, **__: asyncio.sleep(0, ("", turns))
    previous = (before or {}).get("visualization")
    context = {"id": "previous", "root_id": "previous", "visualization": previous}
    user, room = str(ObjectId()), (before or {}).get("chatroom_id") or str(ObjectId())
    state = {
        "question": case["question"],
        "context_memory": {"summary": "", "through": None, "through_id": None},
        "current_message_id": None,
        "space_ids": [space_ids[case["space"]]],
        "document_ids": None,
        "document_names": None,
        "effort_override": effort,
        "visualization_requested": bool(case.get("requested")),
        "user": {"_id": ObjectId(user)},
        "chatroom_id": room,
        "saved_memories": [],
        "visualization_target": None,
        "visualization_context": context if previous else None,
    }
    parts, final = [""], {}
    REFUSALS.clear()
    DRAWS.clear()
    tags = {"user_id": user, "chatroom_id": room, "space_ids": state["space_ids"][0]}
    with tracing.chat_trace(case["question"], tags | {"case": case["id"]}) as span:
        run = chat_graph.RunContext(ui=ui)
        stream = chat_graph.graph.astream(state, stream_mode=["custom", "values"], context=run)
        async for mode, chunk in stream:
            if mode == "custom" and chunk["event"] == "token":
                parts[-1] += chunk["data"]["text"]
            elif mode == "custom" and chunk["event"] == "activity":
                parts.append("")
            elif mode == "values":
                final = chunk
        visualization = final.get("visualization")
        text = "".join(parts)
        if span:
            span.set_outputs(answer_for_review(text, visualization))
    reply = {"_id": ObjectId(), "role": "assistant", "content": text, "citations": []}
    reply["visualization"] = visualization
    asked = context_message({"role": "user", "content": case["question"]})
    return {
        "status": final.get("status"),
        "effort": final.get("reasoning_effort"),
        "trace_id": span.trace_id if span else None,
        "chatroom_id": room,
        "before": parts[0],
        "after": "".join(parts[1:]),
        "visualization": visualization,
        "refused": list(REFUSALS),
        "draws": list(DRAWS),
        "turns": [*turns, asked, context_message(reply)],
    }


def largest_first(operations: list[dict]) -> bool:
    """Whether each chart's rows run from its largest first value down."""
    model = (operations[0].get("createSurface") or {}).get("dataModel") or {}
    for chart in [n for n in surfaces.components(operations) if n.get("component") == "Chart"]:
        rows = model.get(str((chart.get("data") or {}).get("@path", "")).lstrip("/")) or []
        series = chart.get("series") or []
        key = series[0].get("key") if series and isinstance(series[0], dict) else None
        values = [row.get(key) for row in rows if isinstance(row.get(key), int | float)]
        if values != sorted(values, reverse=True):
            return False
    return True


def flowchart(operations: list[dict]) -> dict | None:
    """The graph a drawn flowchart holds, or None."""
    for node in surfaces.components(operations):
        if node.get("component") == "Flowchart":
            return {"title": node.get("label", ""), "nodes": node["nodes"], "edges": node["edges"]}
    return None


def scored(case: dict, found: dict) -> dict:
    """The visual against its case: drawn when expected, in its form, with its items."""
    expect = case["expect"]
    visual = found["visualization"]
    operations = visual["activities"][0]["content"]["operations"] if visual else []
    shown = form(operations) if visual else None
    drawn = json.dumps(operations, ensure_ascii=False)
    forms = expect["form"] if isinstance(expect.get("form"), list) else [expect.get("form")]
    # A visual the case expects and the answer lacks fails every check of what it shows.
    shows = visual is not None or not expect.get("visual")
    return {
        "drawn": visual is not None,
        "form": shown,
        "visual_ok": expect.get("visual") is None or expect["visual"] == (visual is not None),
        # A visual where none was wanted is in no form the case allows.
        "form_ok": not visual
        if expect.get("visual") is False
        else shows and (not visual or "form" not in expect or shown in forms),
        "items_missing": [
            item
            for item in [*expect.get("items", []), *expect.get("periods", [])]
            if not shows or (visual and item not in drawn)
        ],
        "order_ok": shows
        and (not visual or expect.get("order") != "largest first" or largest_first(operations)),
        "answer_first": not visual or bool(found["before"].strip()),
    }


async def traced_routes(case: dict, graph: dict) -> list[dict]:
    """A case's situations walked through a flowchart, in a trace of their own."""
    with mlflow.start_span(name="flowchart_routes") as span:
        span.set_inputs({"case": case["id"], "flowchart": graph})
        found = await routes.scored(case["graph"], graph, case["routes"])
        span.set_outputs(found)
    return found


async def check(cases: list[dict], repeat: int, ui: dict, effort: str | None) -> dict:
    names = {entry["name"]: key for key, entry in (await space_catalog()).items()}
    space_ids = {key: names[name] for key, name in MANIFEST["spaces"].items() if name in names}
    runs = []
    for _ in range(repeat):
        answered: dict[str, dict] = {}
        for case in cases:
            started, found = time.perf_counter(), {}
            # A failed answer is reported with its case, so the others are still measured.
            try:
                after = answered.get(case.get("after"))
                found = await answer(case, space_ids, ui, after, effort)
                report = {"id": case["id"], **scored(case, found), **found}
                if case.get("routes"):
                    visual = report["visualization"]
                    graph = visual and flowchart(visual["activities"][0]["content"]["operations"])
                    report["routes"] = await traced_routes(case, graph) if graph else []
            except Exception as error:
                report = {"id": case["id"], "status": "error", "reason": repr(error)}
                report |= {"trace": traceback.format_exc(limit=-4), "visual_ok": False}
            report["seconds"] = round(time.perf_counter() - started, 1)
            answered[case["id"]] = found
            runs.append({key: value for key, value in report.items() if key != "turns"})
    keys = ("visual_ok", "form_ok", "order_ok", "answer_first")
    situations = [route for run in runs for route in run.get("routes", [])]
    return {
        "cases": len(runs),
        **{key: sum(bool(run.get(key)) for run in runs) for key in keys},
        "items_missing": sum(bool(run.get("items_missing")) for run in runs),
        "situations_routed": f"{sum(route['ok'] for route in situations)} of "
        f"{sum(len(case.get('routes', [])) for case in cases) * repeat}",
        "results": runs,
    }


async def written(cases: list[dict]) -> dict:
    """Each situation walked through its case's own written flowchart, which checks the scorer."""
    found = {case["id"]: await traced_routes(case, case["graph"]) for case in cases}
    wrong = [route for case in found.values() for route in case if not route["ok"]]
    return {"situations": sum(len(case) for case in found.values()), "wrong": wrong}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable answers.")
    parser.add_argument("--set", default="visuals", choices=["visuals", "flowcharts"])
    parser.add_argument("--case", action="append", default=[], help="Only this case id.")
    parser.add_argument("--alias", help="Another alias for the answers than the loop's own.")
    parser.add_argument(
        "--effort", help="A reasoning effort for every answer, as a reader sets it."
    )
    parser.add_argument("--repeat", type=int, default=1, help="Runs of each case.")
    parser.add_argument("--ui", default="/web-tests", help="The web tests folder with the offer.")
    parser.add_argument(
        "--written",
        action="store_true",
        help="Walk each flowchart case's situations through its written flowchart.",
    )
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable answers.")
    if not tracing.reachable(settings.mlflow_tracking_uri):
        parser.error("Each answer is traced: start MLflow with the observability profile.")
    settings.llm_mode = "live"
    tracing.connect(settings.mlflow_tracking_uri, EXPERIMENT)
    cases = chosen_cases(args.set, args.case)
    if args.written:
        report = asyncio.run(written([case for case in cases if case.get("routes")]))
    else:
        answering_model(args.alias)
        recording()
        report = asyncio.run(check(cases, args.repeat, offered_ui(Path(args.ui)), args.effort))
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
