"""Typed read-only tables from the Markdown lines of retrieved passages."""

import math
import re
from collections.abc import Iterator

from knowledge_assistant.tables.store import row_labels
from knowledge_assistant.tables.structure import NUMERIC_TYPES, PERIOD, RESERVED, slug

PIPE = re.compile(r"(?<!\\)\|")
SEPARATOR = re.compile(r":?-{3,}:?")
CURRENCY = re.compile(
    r"\b(?:USD|IDR|EUR|GBP|JPY|CNY|RMB|AUD|CAD|SGD|HKD|INR|MYR|KRW|THB|CHF|VND|Rp)\b|[$€£¥₹₩]"
)
MISSING = {"", "-", "–", "—"}
TOTALS = {"total", "jumlah", "all", "grand total"}


def _cells(line: str) -> list[str]:
    line = line.strip().removeprefix("|")
    if not line.endswith(r"\|"):
        line = line.removesuffix("|")
    return [cell.strip().replace(r"\|", "|") for cell in PIPE.split(line)]


def _blocks(text: str) -> Iterator[tuple[list[str], list[list[str]]]]:
    lines = text.splitlines()
    index = 0
    while index + 1 < len(lines):
        header = _cells(lines[index])
        separator = _cells(lines[index + 1])
        if (
            len(header) < 2
            or len(separator) != len(header)
            or not all(SEPARATOR.fullmatch(cell) for cell in separator)
        ):
            index += 1
            continue
        index += 2
        body = []
        while index < len(lines) and PIPE.search(lines[index]):
            body.append(_cells(lines[index]))
            index += 1
        if body and all(len(row) == len(header) for row in body):
            yield header, body


def _plain(cell: str) -> str:
    return cell.strip().strip("*`_").strip()


def _number(text: str, decimal: str) -> float | None:
    text = CURRENCY.sub("", _plain(text)).replace("%", "").strip().replace("−", "-")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1].strip()
    d, g = (r"\.", ",") if decimal == "." else (",", r"\.")
    if not re.fullmatch(rf"[-+]?(?:\d+|\d{{1,3}}(?:{g}\d{{3}})+)(?:{d}\d+)?", text):
        return None
    value = float(text.replace("," if decimal == "." else ".", "").replace(decimal, "."))
    return value if math.isfinite(value) else None


def _numbers(cells: list[str]) -> list[float | None] | None:
    present = [_plain(text) not in MISSING for text in cells]
    for decimal in (".", ","):
        parsed = [
            _number(text, decimal) if filled else None
            for text, filled in zip(cells, present, strict=True)
        ]
        if any(present) and all(
            value is not None or not filled for value, filled in zip(parsed, present, strict=True)
        ):
            return parsed
    return None


def _column(
    header: str, hint: str, cells: list[str], index: int, used: set[str]
) -> tuple[dict, list]:
    label = _plain(header) or f"Column {index}"
    base = slug(label) or f"column_{index}"
    name = base if base not in used and not base.endswith("_shown") else f"{base}_{index}"
    while name in used:
        name += "_"
    used.add(name)
    terms = " ".join([label, hint, *cells])
    labels = [_plain(cell) for cell in cells if _plain(cell) not in MISSING]
    ordered = bool(labels) and all(PERIOD.fullmatch(cell) for cell in labels)
    parsed = _numbers(cells) if not ordered else None
    unit = ""
    if parsed is None:
        kind = "period" if ordered else "category" if index == 1 else "text"
    elif "%" in terms:
        kind, unit = "percent", "percent"
    elif currency := CURRENCY.search(terms):
        kind, unit = "amount", currency[0]
    else:
        kind = "measure"
    found = {
        "name": name,
        "header": label,
        "label": label,
        "type": kind,
        "unit": unit,
        "kind": "value" if kind in NUMERIC_TYPES else "label",
        "period": label if PERIOD.fullmatch(label) else None,
    }
    return found, parsed if parsed is not None else [_plain(cell) for cell in cells]


def _table(source: dict, title: str, header: list[str], body: list[list[str]]) -> dict | None:
    hints = [""] * len(header)
    if not body[0][0] and all(cell == "%" or CURRENCY.fullmatch(cell) for cell in body[0][1:]):
        hints, *body = body
    if not body:
        return None
    used = set(RESERVED)
    described = [
        _column(name, hint, [row[index - 1] for row in body], index, used)
        for index, (name, hint) in enumerate(zip(header, hints, strict=True), 1)
    ]
    rows = []
    for index, cells in enumerate(body):
        label = _plain(cells[0]).casefold().rstrip(":")
        total = label in TOTALS or label.startswith(("total ", "jumlah "))
        row: dict = {
            "_row": index + 1,
            "row_kind": "total" if total else "data",
            "row_group": None,
            "row_hidden": False,
            "row_unit": None,
        }
        for text, (column, values) in zip(cells, described, strict=True):
            name = column["name"]
            row[name] = values[index]
            if column["kind"] == "value":
                row[f"{name}_shown"] = text if values[index] is not None else None
        rows.append(row)
    columns = [column for column, _ in described]
    return {
        "passage": source,
        "worksheet": None,
        "page": source.get("page_start"),
        "title": title,
        "description": "",
        "rows": len(rows),
        "columns": columns,
        "groups": [],
        "samples": rows[:3],
        "row_labels": row_labels([(c["name"], c["kind"]) for c in columns], rows),
        "records": rows,
    }


def offered(
    sources: list[dict], *, carried: list[dict] | None = None
) -> dict[str, tuple[dict, dict]]:
    tables = {}
    prior = {
        (item["document_id"], item["chunk_id"], item.get("passage_index")): item["alias"]
        for item in carried or []
    }
    reserved = set(prior.values())
    next_alias = 1
    for source in sources:
        if source.get("worksheet") or source.get("result_key"):
            continue
        for index, (header, rows) in enumerate(_blocks(source.get("text", ""))):
            title = source.get("section") or source["filename"]
            if card := _table(source, title, header, rows):
                alias = prior.get((source.get("document_id"), source.get("chunk_id"), index))
                if alias is None:
                    while f"p{next_alias}" in reserved:
                        next_alias += 1
                    alias = f"p{next_alias}"
                    next_alias += 1
                tables[alias] = (source, {**card, "passage_index": index})
    return tables
