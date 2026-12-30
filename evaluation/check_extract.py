"""Paid extraction checks on labelled passages, run in the API image with `--live`."""

import argparse
import asyncio
import json
import re
from pathlib import Path

from knowledge_assistant import lineage
from knowledge_assistant.clients.llm import Refused
from knowledge_assistant.indexing import extract as extracting
from knowledge_assistant.indexing.chunking import chunk_pages
from knowledge_assistant.indexing.extract import Extraction, check, extract
from knowledge_assistant.indexing.page_breaks import continued
from knowledge_assistant.indexing.statements import divide
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker
from lineage_held import scored

CASES = Path(__file__).with_name("extract_cases.json")
# The entity classes that act or hold duties, as the prompt defines them.
PARTIES = {"person", "group", "organization"}


def _holds(names: list[str], spellings: list[str]) -> bool:
    return any(spelling in name for name in names for spelling in spellings)


def _says(stated: list[str], rule: str) -> bool:
    return any(re.search(rule, statement) for statement in stated)


def passages(case: dict) -> list[dict]:
    """The case's passages: its pages cut at the page breaks judged to join, or its one passage."""
    if "pages" in case:
        breaks = case["breaks"]
        return chunk_pages(breaks["pages"], {int(n): how for n, how in breaks["joined"].items()})
    # A worksheet's passage is divided as indexing divides a worksheet's.
    return [
        {
            "text": case["passage"],
            "section": case.get("section"),
            "worksheet": case.get("worksheet"),
        }
    ]


def read_as(passage: dict, statements: list[dict], n: int) -> dict:
    """A passage as indexing holds it, divided into its statements."""
    held = ("page_start", "page_end", "carried", "unconfirmed")
    return {
        "id": f"p{n}",
        "text": passage["text"],
        "section": passage.get("section"),
        "worksheet": passage.get("worksheet"),
        "statements": json.dumps(statements),
    } | {key: passage[key] for key in held if key in passage}


def _read(fact: dict) -> str:
    """A fact's sentence with its conditions, as a case's rules are matched against it."""
    held = " ".join(f"{c['operand']} {c['value']}" for c in fact["constraints"])
    return f"{fact['statement']} {held}".casefold()


def _graded(case: dict, read: list[tuple[str, dict]], named: list[tuple[str, dict]]) -> list[str]:
    """A listed rule's force and constraint, and a listed entity's class, that no fact gives."""
    found = [
        f"Force not {force}: {rule}"
        for rule, force in case.get("forces", {}).items()
        if not any(re.search(rule, said) and fact["force"] == force for said, fact in read)
    ]
    found += [
        f"No constraint {operator} on {operand or 'any operand'}: {rule}"
        for rule, (operand, operator) in case.get("constrained", {}).items()
        if not any(
            re.search(rule, said)
            and any(
                c["operator"] == operator and re.search(operand, c["operand"].casefold())
                for c in fact["constraints"]
            )
            for said, fact in read
        )
    ]
    found += [
        f"Class not {kind}: {spelling}"
        for spelling, kind in case.get("classes", {}).items()
        if not any(spelling in name and mention["type"] == kind for name, mention in named)
    ]
    return found


def misses(case: dict, extractions: list[Extraction], statements: list[list[dict]]) -> list[str]:
    """What the case's checked extractions lack or add against it, one sentence each."""
    context = {"title": case["title"], "description": case["description"]}
    mentions, facts, faults = [], [], []
    found_in = zip(passages(case), extractions, statements, strict=True)
    for n, (passage, extraction, said) in enumerate(found_in):
        named, stated, faulted = check(read_as(passage, said, n), extraction, context)
        mentions += named
        facts += stated
        faults += faulted
    # An answer its checks refuse fails its case, as indexing refuses it.
    if faults:
        return [f"Refused: {fault.detail}" for fault in faults]
    names = [" | ".join([m["name"], *m["aliases"]]).casefold() for m in mentions]
    stated = [_read(fact) for fact in facts]
    found = [f"Not named by a fact: {group}" for group in case["named"] if not _holds(names, group)]
    found += [f"Not stated: {rule}" for rule in case.get("states", []) if not _says(stated, rule)]
    found += [f"Stated: {rule}" for rule in case.get("never_states", []) if _says(stated, rule)]
    values = [(fact["value"] or "").casefold() for fact in facts]
    valued = list(zip(stated, values, strict=True))
    found += [
        f"Not valued {value}: {rule}"
        for rule, value in case.get("values", {}).items()
        if not any(re.search(rule, said) and re.search(value, held) for said, held in valued)
    ]
    read = list(zip(stated, facts, strict=True))
    found += _graded(case, read, list(zip(names, mentions, strict=True)))
    found += [
        f"Named: {m['name']}"
        for m in mentions
        # A forbidden name counts as a whole word or its plural, so "page" is not in "stoppage".
        if any(
            re.search(rf"(?<!\w){re.escape(text)}(?:e?s)?(?!\w)", m["name"].casefold())
            for text in case["never_named"]
        )
    ]
    found += [
        f"A list named as one entity: {m['name']}"
        for m in mentions
        if any(text in m["name"].casefold() for text in case["joined"])
    ]
    # A party the passage never names comes from the description, and one party holds a duty.
    text = " ".join(passage["text"] for passage in passages(case)).casefold()
    described = f"{case['title']}\n{case['description']}".casefold()
    parties = [m for m in mentions if m["type"] in PARTIES]
    addressed = {m["name"] for m in parties if m["name"].casefold() not in text}
    addressed = sorted(name for name in addressed if name.casefold() in described)
    if len(addressed) > 1:
        found.append(f"Several parties addressed: {', '.join(addressed)}")
    if case.get("no_facts") and facts:
        found.append(f"Facts from a passage that states none: {len(facts)}")
    return found


async def _no_progress(_: int) -> None:
    return None


async def _kept(_: list[dict]) -> None:
    """A case's chunks are stored nowhere, so no chunk names its answer."""
    return None


async def _case(
    case: dict, recorded: dict[str, dict] | None, tracker: UsageTracker
) -> tuple[dict, list[Extraction], list[list[dict]], dict | None]:
    """The case with its page breaks judged, its extractions and its statements."""
    found_breaks = None
    if "pages" in case:
        # The page breaks are judged as indexing judges them, and a replay reads the judgments.
        if recorded:
            found_breaks = recorded["breaks"][case["id"]]
        else:
            pages, joined = await continued(case["pages"], tracker)
            found_breaks = {"pages": pages, "joined": {str(at): how for at, how in joined.items()}}
        case = case | {"breaks": found_breaks}
    if recorded:
        found = recorded["extractions"][case["id"]]
        extractions = [Extraction.model_validate(each) for each in found]
        return case, extractions, recorded["statements"][case["id"]], found_breaks
    # A fact cites the statements its passage is divided into, as indexing divides it first.
    read = passages(case)
    said = [(await divide(passage, tracker))[0] for passage in read]
    chunks = [read_as(p, s, n) for n, (p, s) in enumerate(zip(read, said, strict=True))]
    context = {"title": case["title"], "description": case["description"]}
    await extract(chunks, context, tracker, _no_progress)
    # Each passage's answer is kept once its checks pass, as indexing keeps it.
    kept = {row["_id"]: row["answer"] for row in lineage.answers.rows}
    extractions = [
        Extraction.model_validate(kept[c["extraction_answer"]])
        if c.get("extraction_answer")
        else Extraction(entities=[], facts=[])
        for c in chunks
    ]
    return case, extractions, said, found_breaks


async def check_cases(cases: list[dict], recorded: dict[str, dict] | None) -> tuple[dict, dict]:
    with scored("extract"):
        return await _checked_cases(cases, recorded)


async def _checked_cases(cases: list[dict], recorded: dict[str, dict] | None) -> tuple[dict, dict]:
    tracker = UsageTracker()
    extracting.keep_extractions = _kept
    outputs, said, breaks, results = {}, {}, {}, []
    refusals: dict[str, list[str]] = {}
    for case in cases:
        before = len(tracker.refused)
        try:
            case, outputs[case["id"]], said[case["id"]], judged = await _case(
                case, recorded, tracker
            )
        except Refused as refused:
            # A refused answer fails its case as indexing fails its document, and the others go on.
            results.append({"id": case["id"], "misses": [f"Refused: {refused}"]})
            continue
        finally:
            # Every answer refused on the way stays in the report, though a correction put it right.
            if found := tracker.refused[before:]:
                refusals[case["id"]] = found
        if judged is not None:
            breaks[case["id"]] = judged
        results.append(
            {"id": case["id"], "misses": misses(case, outputs[case["id"]], said[case["id"]])}
        )
    wrong = [result for result in results if result["misses"]]
    report = {"cases": len(cases), "errors": len(wrong), "results": wrong, "refusals": refusals}
    kept = {k: [each.model_dump() for each in v] for k, v in outputs.items()}
    record = {"statements": said, "extractions": kept, "breaks": breaks}
    return report | {"usage": tracker.totals()}, record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable extraction checks.")
    parser.add_argument("--case", action="append", default=[], help="Run only this case.")
    parser.add_argument("--record", type=Path, help="Write each case's statements and facts here.")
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
