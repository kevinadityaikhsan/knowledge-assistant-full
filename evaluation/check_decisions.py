"""Paid checks of Jev's decisions on labeled cases, run in the API image."""

import argparse
import asyncio
import json
import time
from math import sumprod
from pathlib import Path

from bs4 import BeautifulSoup
from langchain_core.runnables import RunnableLambda

from knowledge_assistant.chat import proof
from knowledge_assistant.chat.analysis import ASKED, as_written, decision_analysis, decision_context
from knowledge_assistant.clients.embedding import embed_query
from knowledge_assistant.decisions import decide
from knowledge_assistant.indexing import conflicts, page_breaks, suggest
from knowledge_assistant.indexing.resolve import judge_merges
from knowledge_assistant.indexing.statements import divide
from knowledge_assistant.knowledge.identity import identity_key, identity_keys
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.html import printed
from knowledge_assistant.tables.discovery import candidates, leading, ordered
from knowledge_assistant.tables.structure import phrase
from knowledge_assistant.usage.tracker import UsageTracker
from lineage_held import scored


async def routing(sets: dict[str, list[dict]], tracker: UsageTracker) -> dict:
    """Each case is scored on the decision its set is named after, with every question asked."""
    results = []
    for name, cases in sets.items():
        for case in cases:
            state = {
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
        "key": identity_key(name),
        "type": kind,
        "aliases": aliases,
        "keys": sorted(identity_keys([name, *aliases])),
    }


async def merge(cases: list[dict], tracker: UsageTracker) -> dict:
    pairs = [
        (
            entity(case["first"], case.get("first_aliases", []), case["type"]),
            entity(
                case["second"],
                case.get("second_aliases", []),
                case.get("second_type", case["type"]),
            ),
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
    """Each rule judged with its neighbours as indexing judges them, its passages read here."""
    given = [rule for case in cases for rule in (case["rule"], *case["others"])]
    placed = {(rule["filename"], rule["statement"]): rule for rule in given}

    async def read(rules: list[dict]) -> list[dict]:
        return [placed[rule["filename"], rule["statement"]] for rule in rules]

    def alone(rule: dict) -> dict:
        return {"filename": rule["filename"], "statement": rule["statement"]}

    judged = [
        await conflicts.judge(
            alone(case["rule"]), [alone(other) for other in case["others"]], tracker, read
        )
        for case in cases
    ]
    results = [
        {"id": case["id"], "other": other["statement"], "expected": other["contradicts"]}
        | {"chance": chance, "ok": (chance >= conflicts.CONTRADICTS) == other["contradicts"]}
        for case, chances in zip(cases, judged, strict=True)
        for other, (chance, _) in zip(case["others"], chances, strict=True)
    ]
    wrong = {result["id"] for result in results if not result["ok"]}
    return {"cases": len(cases), "errors": len(wrong), "results": results}


def proof_misses(case: dict, quotes: list[str]) -> dict:
    """What the marks lack, what they add, and any mark holding words no mark may hold."""
    missing = [phrase for phrase in case["proves"] if not any(phrase in quote for quote in quotes)]
    wanted = case["proves"] + case["allowed"]
    extra = [quote for quote in quotes if not any(phrase in quote for phrase in wanted)]
    # A mark wider than its claim, as a whole row for one of its cells, holds words of another.
    marked = [q for q in quotes if any(word in q for word in case.get("excludes", []))]
    return {
        "missing": missing,
        "extra": extra,
        "marked": marked,
        "ok": not (missing or extra or marked),
    }


async def proof_review(cases: list[dict], tracker: UsageTracker) -> dict:
    """Each claim's highlights hold every phrase that proves it and nothing outside the allowed."""
    results = []
    for case in cases:
        statements, _ = await divide({"text": case["passage"]}, tracker)
        quotes = [printed(quote) for quote in await proof.judge(case["claim"], statements, tracker)]
        results.append({"id": case["id"], **proof_misses(case, quotes)})
    return {
        "cases": len(cases),
        "errors": sum(not result["ok"] for result in results),
        "results": results,
    }


async def open_question_review(cases: list[dict], tracker: UsageTracker) -> dict:
    """Whether each suggested question is kept, as indexing judges its pair alone."""
    results = []
    for case in cases:
        asked = {"en": case["en"], "id": case["id_text"], "entities": []}
        kept = bool(await suggest.well_asked([asked], tracker))
        results.append({"id": case["id"], "kept": kept, "ok": kept == case["kept"]})
    return {
        "cases": len(cases),
        "errors": sum(not result["ok"] for result in results),
        "results": results,
    }


async def page_break_review(cases: list[dict], tracker: UsageTracker) -> dict:
    """How each page break goes on, judged as indexing judges it from the two pages' HTML."""
    results = []
    for case in cases:
        pages = [BeautifulSoup(case[side], "html.parser") for side in ("ending", "next")]
        pair = page_breaks.breaks(pages).get(0)
        found = await page_breaks.judged(1, *pair, tracker) if pair else "never asked"
        results.append({"id": case["id"], "found": found, "ok": found == case["expected"]})
    return {
        "cases": len(cases),
        "errors": sum(not result["ok"] for result in results),
        "results": results,
    }


async def table_order(cases: list[dict]) -> dict:
    """The table each question is offered first, from its tables ranked as an answer ranks them."""
    results = []
    for case in cases:
        question, tables = case["question"], case["tables"]
        held = {table["title"]: {w for v in table["values"] for w in v.split()} for table in tables}
        holding = {word: {t for t in held if word in held[t]} for word in phrase(question).split()}
        texts = [f"{table['title']} {table['description']}" for table in tables]
        asked, *vectors = [(await embed_query(text))[0] for text in (question, *texts)]
        close = {
            table["title"]: sumprod(asked, v) for table, v in zip(tables, vectors, strict=True)
        }
        found = [
            {
                **table,
                "document_id": "",
                "chunk_id": table["title"],
                "table": table["title"],
                "columns": [{"label": label} for label in table["columns"]],
            }
            for table in sorted(tables, key=lambda table: close[table["title"]], reverse=True)
        ]
        called = ordered(
            question, found, {word: holding[word] for word in holding if holding[word]}
        )
        pairs = [
            ({}, {**table, "row_labels": leading(table["values"], table["words"])})
            for table in called
        ]
        offered = [card["title"] for _, card in await candidates(case["question"], pairs)]
        first = next(iter(offered), None)
        results.append({"id": case["id"], "offered": offered, "ok": first == case["expected"]})
    return {
        "cases": len(cases),
        "errors": sum(not result["ok"] for result in results),
        "results": results,
    }


async def check(chosen: str, decisions: list[str]) -> dict:
    with scored(chosen):
        return await _check(chosen, decisions)


async def _check(chosen: str, decisions: list[str]) -> dict:
    cases = json.loads(Path(__file__).with_name("decision_cases.json").read_text(encoding="utf-8"))
    tracker = UsageTracker()
    if chosen == "merge":
        report = await merge(cases["merge"], tracker)
    elif chosen == "conflicts":
        report = await conflict_review(cases["conflicts"], tracker)
    elif chosen == "proof":
        report = await proof_review(cases["proof"], tracker)
    elif chosen == "open_questions":
        report = await open_question_review(cases["open_questions"], tracker)
    elif chosen == "page_breaks":
        report = await page_break_review(cases["page_breaks"], tracker)
    elif chosen == "tables":
        ranked = RunnableLambda(table_order).with_config(callbacks=[tracker])
        report = await ranked.ainvoke(cases["tables"])
    else:
        sets = {name: cases[name] for name in decisions or ASKED}
        report = await routing(sets, tracker)
    # Every answer refused on the way stays in the report, though a correction put it right.
    return report | {"refusals": tracker.refused, "usage": tracker.totals()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable decision checks.")
    parser.add_argument(
        "--set",
        choices=(
            "routing",
            "merge",
            "conflicts",
            "tables",
            "proof",
            "page_breaks",
            "open_questions",
        ),
        required=True,
        help="Sets to check.",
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
