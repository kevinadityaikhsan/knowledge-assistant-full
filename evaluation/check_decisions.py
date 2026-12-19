"""Paid checks of Jev's decisions on labeled cases, run in the API image."""

import argparse
import asyncio
import json
import time
from math import sumprod
from pathlib import Path

from langchain_core.runnables import RunnableLambda

from knowledge_assistant.chat import proof
from knowledge_assistant.chat.analysis import ASKED, as_written, decision_analysis, decision_context
from knowledge_assistant.clients.embedding import embed_query
from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.decisions import decide
from knowledge_assistant.indexing import conflicts
from knowledge_assistant.indexing.resolve import judge_merges
from knowledge_assistant.indexing.statements import divide
from knowledge_assistant.knowledge.identity import identity_keys
from knowledge_assistant.settings import settings
from knowledge_assistant.tables.discovery import NAMED_LABELS, candidates, nearest
from knowledge_assistant.tables.structure import phrase
from knowledge_assistant.usage.tracker import UsageTracker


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
        for other, chance in zip(case["others"], chances, strict=True)
    ]
    wrong = {result["id"] for result in results if not result["ok"]}
    return {"cases": len(cases), "errors": len(wrong), "results": results}


async def proof_review(cases: list[dict], tracker: UsageTracker) -> dict:
    """Each claim's highlights hold every phrase that proves it and nothing outside the allowed."""
    results = []
    for case in cases:
        statements = await divide({"text": case["passage"]}, tracker)
        quotes = await proof.judge(case["claim"], statements, tracker)
        missing = [
            phrase for phrase in case["proves"] if not any(phrase in quote for quote in quotes)
        ]
        wanted = case["proves"] + case["allowed"]
        extra = [quote for quote in quotes if not any(phrase in quote for phrase in wanted)]
        ok = not missing and not extra
        results.append({"id": case["id"], "missing": missing, "extra": extra, "ok": ok})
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
        named = await rows(
            f"UNWIND $lists AS labels RETURN {NAMED_LABELS.format(labels='labels')} AS named",
            lists=[table["values"] for table in tables],
            words=f" {phrase(question)} ",
        )
        texts = [f"{table['title']} {table['description']}" for table in tables]
        asked, *vectors = [await embed_query(text) for text in (question, *texts)]
        close = {
            table["title"]: sumprod(asked, v) for table, v in zip(tables, vectors, strict=True)
        }
        cards = {
            table["title"]: {
                **table,
                "document_id": "",
                "table": table["title"],
                "columns": [{"label": label} for label in table["columns"]],
                "labels": row["named"],
                "row_labels": list(dict.fromkeys([*row["named"], *table["values"]])),
            }
            for table, row in zip(tables, named, strict=True)
        }
        found = sorted(cards.values(), key=lambda table: close[table["title"]], reverse=True)
        pairs = [({}, table) for table in nearest(question, found)]
        offered = [card["title"] for _, card in await candidates(case["question"], pairs)]
        first = next(iter(offered), None)
        results.append({"id": case["id"], "offered": offered, "ok": first == case["expected"]})
    return {
        "cases": len(cases),
        "errors": sum(not result["ok"] for result in results),
        "results": results,
    }


async def check(chosen: str, decisions: list[str]) -> dict:
    cases = json.loads(Path(__file__).with_name("decision_cases.json").read_text(encoding="utf-8"))
    tracker = UsageTracker()
    if chosen == "merge":
        report = await merge(cases["merge"], tracker)
    elif chosen == "conflicts":
        report = await conflict_review(cases["conflicts"], tracker)
    elif chosen == "proof":
        report = await proof_review(cases["proof"], tracker)
    elif chosen == "tables":
        ranked = RunnableLambda(table_order).with_config(callbacks=[tracker])
        report = await ranked.ainvoke(cases["tables"])
    else:
        sets = {name: cases[name] for name in decisions or ASKED}
        report = await routing(sets, tracker)
    return report | {"usage": tracker.totals()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable decision checks.")
    parser.add_argument(
        "--set",
        choices=("routing", "merge", "conflicts", "tables", "proof"),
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
