"""Paid table structure checks on labelled worksheet tables, run in the API image with `--live`."""

import argparse
import asyncio
import json
import time
from collections import defaultdict
from pathlib import Path

from openpyxl.utils.cell import coordinate_from_string

from knowledge_assistant.clients.llm import Refused
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.tables import specify, structure
from knowledge_assistant.tables.observations import observed
from knowledge_assistant.tables.store import row_label
from knowledge_assistant.tables.structure import Table, records
from knowledge_assistant.usage.tracker import UsageTracker
from lineage_held import scored

DOCUMENTS = Path(__file__).with_name("documents")
CASES = Path(__file__).with_name("table_cases.json")


class Answers:
    """The specifying model's answers by worksheet, recorded from live calls or replayed."""

    def __init__(self, recorded: dict[str, list[dict]] | None) -> None:
        self.replaying = recorded is not None
        self.by_sheet: dict[str, list[dict]] = recorded or {}
        self.sheet = ""
        self.served: dict[str, int] = defaultdict(int)
        self.live = specify.chat_model

    def chat_model(self, alias: str, **options: object) -> "Answers":
        self.model = None if self.replaying else self.live(alias, **options)
        return self

    def with_structured_output(self, schema: type, **options: object) -> "Answers":
        if self.model:
            self.model = self.model.with_structured_output(schema, **options)
        return self

    async def ainvoke(self, messages: list, **options: object) -> structure.SheetSpec:
        answers = self.by_sheet.setdefault(self.sheet, [])
        if self.model:
            answer = await self.model.ainvoke(messages, **options)
            answers.append(answer.model_dump() if answer else None)
            return answer
        attempt = self.served[self.sheet]
        if attempt >= len(answers):
            raise LookupError(f"{self.sheet} has no recorded answer {attempt + 1}")
        self.served[self.sheet] += 1
        return answers[attempt] and structure.SheetSpec.model_validate(answers[attempt])


def holds(table: Table, cell: str) -> bool:
    """Whether the table reads the cell as one of its own rows and columns."""
    letter, row = coordinate_from_string(cell)
    return row in table.layout.rows and any(c.letter == letter for c in table.columns)


def _column_faults(case: dict, table: Table) -> list[str]:
    columns = {column.letter: column for column in table.columns}
    wrong = []
    for letter, want in case.get("columns", {}).items():
        column = columns.get(letter)
        if column is None:
            wrong.append(f"{letter} is no column")
            continue
        if "types" in want and column.type not in want["types"]:
            wrong.append(f"{letter} is {column.type}, not {' or '.join(want['types'])}")
        for field in ("period", "parent"):
            if field in want and getattr(column, field) != want[field]:
                wrong.append(f"{letter} {field} is {getattr(column, field)!r}, not {want[field]!r}")
    for letters in case.get("same_label", []):
        if len({columns[letter].label for letter in letters if letter in columns}) != 1:
            wrong.append(f"{', '.join(letters)} do not share one label")
    for letters in case.get("distinct_labels", []):
        labels = [columns[letter].label for letter in letters if letter in columns]
        if len(set(labels)) != len(letters):
            wrong.append(f"{', '.join(letters)} do not have a label each: {labels}")
    return wrong


def _row_faults(case: dict, table: Table) -> list[str]:
    names = {column.letter: column.name for column in table.columns}
    stored = observed(table)
    rows: dict[int, dict] = {}
    for row in stored.rows:
        rows.setdefault(row["_row"], row)
    wrong = []
    for number, want in case.get("rows", {}).items():
        row = rows.get(int(number))
        if row is None:
            wrong.append(f"row {number} is missing")
            continue
        if "kinds" in want and row["row_kind"] not in want["kinds"]:
            wrong.append(f"row {number} is {row['row_kind']}, not {' or '.join(want['kinds'])}")
        if "unit" in want and row["row_unit"] != want["unit"]:
            wrong.append(f"row {number} unit is {row['row_unit']}, not {want['unit']}")
        # A query matches a row's group and its labels, which carry a heading over the row.
        named = f"{row['row_group'] or ''} · {row_label(row, stored.columns)}"
        if "group" in want and want["group"] not in named.casefold():
            wrong.append(f"row {number} names no {want['group']}: {named!r}")
        for letter, text in want.get("labels", {}).items():
            if row.get(names.get(letter, "")) != text:
                wrong.append(f"row {number} {letter} is {row.get(names.get(letter, ''))!r}")
    return wrong


def _value_faults(case: dict, table: Table) -> list[str]:
    names = {column.letter: column.name for column in table.columns}
    cells = {row["_row"]: row for row in records(table)}
    wrong = []
    for cell, want in case.get("values", {}).items():
        letter, number = coordinate_from_string(cell)
        value = cells.get(number, {}).get(names.get(letter, ""))
        same = value == want if want is None or isinstance(want, str) else value == float(want)
        if not same:
            wrong.append(f"{cell} reads {value!r}, not {want!r}")
    return wrong


def _note_faults(case: dict, table: Table) -> list[str]:
    notes: dict[str, str] = defaultdict(str)
    for plain, note in table.marks.values():
        notes[plain] += note.casefold()
    wanted = case.get("notes", {}).items()
    return [f"{text} has no note of {want}" for text, want in wanted if want not in notes[text]]


def faults(case: dict, tables: list[Table]) -> list[str]:
    """What the worksheet's tables get wrong of the case, empty when they meet it."""
    found = [table for table in tables if holds(table, case["cell"])]
    if len(found) != 1:
        return [f"{len(found)} tables hold {case['cell']}"]
    table = found[0]
    outside = [cell for cell in case.get("outside", []) if any(holds(t, cell) for t in tables)]
    wrong = [f"a table holds {cell}" for cell in outside]
    if "row_count" in case and len(table.layout.rows) != case["row_count"]:
        wrong.append(f"{len(table.layout.rows)} rows, not {case['row_count']}")
    for check in (_column_faults, _row_faults, _note_faults, _value_faults):
        wrong += check(case, table)
    return wrong


async def check(chosen: list[str], answers: Answers | None = None) -> dict:
    with scored("tables"):
        return await _checked(chosen, answers)


async def _checked(chosen: list[str], answers: Answers | None) -> dict:
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    cases = [case for case in cases if not chosen or case["id"] in chosen]
    if unknown := set(chosen) - {case["id"] for case in cases}:
        raise SystemExit(f"Unknown cases: {', '.join(sorted(unknown))}")
    tracker = UsageTracker()
    by_workbook: dict[str, list[dict]] = defaultdict(list)
    for case in cases:
        by_workbook[case["workbook"]].append(case)
    results = []
    for workbook, listed in by_workbook.items():
        path = DOCUMENTS / workbook
        parsed = spreadsheets.read(path.read_bytes(), path.suffix.lstrip("."))
        sheets = {case["worksheet"] for case in listed}
        started = time.monotonic()
        before = len(tracker.refused)
        tables, unread = [], {}
        for sheet in (s for s in parsed if s.name in sheets):
            if answers:
                answers.sheet = f"{workbook}|{sheet.name}"
            try:
                tables += (
                    await specify.specify(sheet, specify.workbook_notes(parsed, sheet), tracker)
                )[0]
            except LookupError:
                unread[sheet.name] = "the recorded answers end before the checks accept one"
            except ApiError as error:
                unread[sheet.name] = str(error.__cause__ or error)
            except Refused as refused:
                # A worksheet still refused at its bound fails its cases, and the others go on.
                unread[sheet.name] = str(refused)
        seconds = round(time.monotonic() - started, 1)
        for case in listed:
            on_sheet = [table for table in tables if table.layout.worksheet == case["worksheet"]]
            wrong = [unread[case["worksheet"]]] if case["worksheet"] in unread else []
            wrong = wrong or faults(case, on_sheet)
            result = {"case": case["id"], "faults": wrong, "workbook_seconds": seconds}
            # Every answer refused on the way stays in the report, though a correction put it right.
            results.append(result | {"refusals": tracker.refused[before:]})
    failed = [result for result in results if result["faults"]]
    return {"cases": len(results), "failed": len(failed), "results": results} | {
        "usage": tracker.totals()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run billable structure checks.")
    parser.add_argument("--case", action="append", default=[], help="Run only this case.")
    parser.add_argument("--alias", default=specify.ALIAS, help="Model alias that specifies.")
    parser.add_argument("--record", type=Path, help="Write each spec the model returns here.")
    parser.add_argument("--replay", type=Path, help="Score recorded specs without model calls.")
    args = parser.parse_args()
    if not args.live and not args.replay:
        parser.error("Pass --live to run billable table structure checks, or --replay.")
    answers = None
    if args.record or args.replay:
        recorded = json.loads(args.replay.read_text(encoding="utf-8")) if args.replay else None
        answers = Answers(recorded)
        specify.chat_model = answers.chat_model
    settings.llm_mode = "live"
    specify.ALIAS = args.alias
    report = asyncio.run(check(args.case, answers))
    if args.record:
        args.record.write_text(json.dumps(answers.by_sheet, indent=1, ensure_ascii=False))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(bool(report["failed"]))


if __name__ == "__main__":
    main()
