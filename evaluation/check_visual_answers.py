"""Paid checks of answers that may show a visual, run in the API image with `--live`."""

import argparse
import asyncio
import json
import re
import time
import traceback
from pathlib import Path

from bson import ObjectId

from check_visual_agent import form, offered_ui
from corpus import MANIFEST
from knowledge_assistant.chat import generation, grounding
from knowledge_assistant.chat import graph as chat_graph
from knowledge_assistant.chat.memory import context_message
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.settings import settings
from knowledge_assistant.spaces.catalog import space_catalog
from knowledge_assistant.visualizations import datasets, surfaces
from knowledge_assistant.visualizations.surfaces import SurfaceRefused

CASES = Path(__file__).with_name("visual_answers.json")


def chosen_cases(chosen: str, ids: list[str]) -> list[dict]:
    """The cases of one set, or all, narrowed to the ids given and the cases they follow."""
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    cases = [case for case in cases if chosen == "all" or case.get("set") == chosen]
    wanted = set(ids)
    for case in reversed(cases):
        if case["id"] in wanted and case.get("after"):
            wanted.add(case["after"])
    return [case for case in cases if not ids or case["id"] in wanted]


REFUSALS: list[dict] = []


def recording_refusals() -> None:
    """Each call the visual agent had refused, with its reason and arguments, for the report."""
    operations = generation.visual_agent._operations

    def recorded(call: dict, *args: object) -> list[dict]:
        try:
            return operations(call, *args)
        except SurfaceRefused as reason:
            REFUSALS.append({"reason": str(reason), "arguments": call["args"]})
            raise

    generation.visual_agent._operations = recorded


def answering_model(alias: str | None) -> None:
    """Answers written by another alias than the one the answer loop uses, if given."""
    if alias:
        generation.chat_model = lambda _, **options: chat_model(alias, **options)


async def answer(
    case: dict, space_ids: dict, ui: dict, before: dict | None, effort: str | None
) -> dict:
    """One question answered by the app's graph, with its prose around the visual it shows."""
    turns = before["turns"] if before else []
    chat_graph.recall = lambda *_, **__: asyncio.sleep(0, ("", turns))
    previous = (before or {}).get("visualization")
    context = {"id": "previous", "root_id": "previous", "visualization": previous}
    state = {
        "question": case["question"],
        "context_memory": {"summary": "", "through": None, "through_id": None},
        "current_message_id": None,
        "space_ids": [space_ids[case["space"]]],
        "document_ids": None,
        "document_names": None,
        "effort_override": effort,
        "visualization_requested": bool(case.get("requested")),
        "user": {"_id": ObjectId()},
        "chatroom_id": str(ObjectId()),
        "saved_memories": [],
        "visualization_target": None,
        "visualization_context": context if previous else None,
    }
    parts, final = [""], {}
    REFUSALS.clear()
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
    reply = {"_id": ObjectId(), "role": "assistant", "content": text, "citations": []}
    reply["visualization"] = visualization
    asked = context_message({"role": "user", "content": case["question"]})
    queries = {
        key: datasets.prepared(found) for key, found in final.get("query_results", {}).items()
    }
    sources = final.get("sources", [])
    # A source's document title, such as its edition year, is evidence the prose may cite.
    texts = [case["question"], *(f"{s.get('filename', '')} {s.get('text', '')}" for s in sources)]
    allowed = surfaces.allowed_numbers(datasets.with_turns(queries), texts)
    return {
        "status": final.get("status"),
        "effort": final.get("reasoning_effort"),
        "untraced_numbers": grounding.unsupported(text, allowed),
        "before": parts[0],
        "after": "".join(parts[1:]),
        "visualization": visualization,
        "refused": list(REFUSALS),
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


def repeated(text: str) -> list[str]:
    """The sentences an answer writes more than once, compared without citations and spacing."""
    plain = [
        " ".join(re.sub(r"\[\d+\]", "", sentence).split()).lower()
        for sentence in re.split(r"(?<=[.!?])\s+", text)
    ]
    return [s for at, s in enumerate(plain) if s and s in plain[:at]]


def scored(case: dict, found: dict) -> dict:
    """The answer against its case: drawn when expected, in its form, with its items and facts."""
    expect = case["expect"]
    visual = found["visualization"]
    operations = visual["activities"][0]["content"]["operations"] if visual else []
    shown = form(operations) if visual else None
    drawn = json.dumps(operations, ensure_ascii=False)
    text = found["before"] + found["after"] + drawn
    forms = expect["form"] if isinstance(expect.get("form"), list) else [expect.get("form")]
    return {
        "drawn": visual is not None,
        "form": shown,
        "visual_ok": expect.get("visual") is None or expect["visual"] == (visual is not None),
        # A visual where none was wanted is in no form the case allows.
        "form_ok": not visual
        if expect.get("visual") is False
        else not visual or "form" not in expect or shown in forms,
        "items_missing": [
            item
            for item in [*expect.get("items", []), *expect.get("periods", [])]
            if visual and item not in drawn
        ],
        "order_ok": not visual
        or expect.get("order") != "largest first"
        or largest_first(operations),
        "facts_missing": [fact for fact in expect.get("facts", []) if fact not in text],
        "repeated": repeated(found["before"] + found["after"]),
        "answer_first": not visual or bool(found["before"].strip()),
    }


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
            except Exception as error:
                report = {"id": case["id"], "status": "error", "reason": repr(error)}
                report |= {"trace": traceback.format_exc(limit=-4), "visual_ok": False}
            report["seconds"] = round(time.perf_counter() - started, 1)
            answered[case["id"]] = found
            runs.append({key: value for key, value in report.items() if key != "turns"})
    keys = ("visual_ok", "form_ok", "order_ok", "answer_first")
    return {
        "cases": len(runs),
        **{key: sum(bool(run.get(key)) for run in runs) for key in keys},
        "items_missing": sum(bool(run.get("items_missing")) for run in runs),
        "facts_missing": sum(bool(run.get("facts_missing")) for run in runs),
        "repeated": sum(bool(run.get("repeated")) for run in runs),
        "untraced_numbers": sum(bool(run.get("untraced_numbers")) for run in runs),
        "results": runs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable answers.")
    parser.add_argument("--set", default="development", help="development, test, regression or all")
    parser.add_argument("--case", action="append", default=[], help="Only this case id.")
    parser.add_argument("--alias", help="Another alias for the answers than the loop's own.")
    parser.add_argument(
        "--effort", help="A reasoning effort for every answer, as a reader sets it."
    )
    parser.add_argument("--repeat", type=int, default=1, help="Runs of each case.")
    parser.add_argument("--ui", default="/web-tests", help="The web tests folder with the offer.")
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable answers.")
    settings.llm_mode = "live"
    answering_model(args.alias)
    recording_refusals()
    cases = chosen_cases(args.set, args.case)
    report = asyncio.run(check(cases, args.repeat, offered_ui(Path(args.ui)), args.effort))
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
