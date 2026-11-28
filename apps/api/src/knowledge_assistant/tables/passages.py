"""Reads Markdown tables from retrieved passages into typed DuckDB tables."""

import os
import re
import tempfile

import duckdb

from knowledge_assistant.tables.store import BRIEF_LABELS, write_rows
from knowledge_assistant.tables.structure import (
    CURRENCY_MAP,
    RESERVED,
    clean_label,
    extract_period,
    slug,
)

SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
MISSING = {"", "-", "–", "—", "n/a", "na", "nil", "..", "..."}
TOTAL_RE = re.compile(r"^(?:grand\s+total|total|jumlah|all\s+(?!other\b)|keseluruhan)\b", re.I)
SUBTOTAL_RE = re.compile(r"^(?:sub[\s-]?total)\b", re.I)
LEAD_IN_RE = re.compile(
    r"^(?:the\s+following\s+table\s+(?:presents?|presented|shows?|summarizes?|sets?\s+out|"
    r"sets?\s+forth)\s+(?:the\s+)?(?:percentages?\s+of\s+(?:our\s+)?|breakdown\s+of\s+"
    r"(?:our\s+)?|percentage\s+breakdown\s+of\s+(?:our\s+)?)?)",
    re.I,
)
TRAILING_PERIOD_RE = re.compile(
    r"\s+(?:for|in|across|during)\s+(?:the\s+)?(?:years?|periods?|fiscal\s+years?)\b.*$",
    re.I,
)
MD_WRAP = re.compile(r"[*_`]")
DOT_THOUS = re.compile(r"^\d{1,3}(?:\.\d{3})+(?:,\d+)?$")
COMMA_THOUS = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
COMMA_DEC = re.compile(r"^\d+,\d{1,2}$")
DOT_DEC = re.compile(r"^\d+\.\d+$")
PLAIN_INT = re.compile(r"^\d+$")


def _cells(line: str) -> list[str]:
    return [MD_WRAP.sub("", c).strip() for c in line.strip().strip("|").split("|")]


def _strip_affixes(raw: str) -> tuple[str, bool, str]:
    text, neg = raw.strip(), False
    if text.startswith("(") and text.endswith(")"):
        neg, text = True, text[1:-1].strip()
    elif text[:1] in {"-", "−", "+"}:
        neg, text = text[0] != "+", text[1:].strip()
    text = text[:-1].strip() if text.endswith("%") else text
    cur, low = "", text.lower()
    for tok, code in CURRENCY_MAP.items():
        if low.startswith(tok) and text[len(tok) :].strip()[:1].isdigit():
            cur, text = code, text[len(tok) :].strip()
            break
        if low.endswith(tok) and text[: -len(tok)].strip()[:1].isdigit():
            cur, text = code, text[: -len(tok)].strip()
            break
    return text.replace(" ", ""), neg, cur


def _detect_locale(samples: list[str]) -> str:
    dot = comma = False
    for raw in samples:
        if raw.lower() in MISSING:
            continue
        core, _, _ = _strip_affixes(raw)
        comma |= bool(DOT_THOUS.match(core) or COMMA_DEC.match(core))
        dot |= bool(COMMA_THOUS.match(core) or DOT_DEC.match(core))
    return "mixed" if (dot and comma) else ("comma" if comma else "dot")


def _parse_num(raw: str, locale: str) -> tuple[float | None, bool, str]:
    if raw.strip().lower() in MISSING:
        return None, True, ""
    if locale == "mixed":
        return None, False, ""
    core, neg, cur = _strip_affixes(raw)
    pats = (
        (DOT_THOUS, COMMA_DEC, PLAIN_INT)
        if locale == "comma"
        else (COMMA_THOUS, DOT_DEC, PLAIN_INT)
    )
    if not core or not any(p.match(core) for p in pats):
        return None, False, ""
    norm = core.replace(".", "").replace(",", ".") if locale == "comma" else core.replace(",", "")
    num = float(norm)
    return (-num if neg else num), True, cur


def _table_heading(lines: list[str], start: int) -> str:
    for back in range(start - 1, max(-1, start - 6), -1):
        raw = lines[back].strip()
        if not raw or "|" in raw:
            continue
        cleaned = MD_WRAP.sub("", raw).lstrip("#").strip()
        parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
        cand = (parts[-1] if parts else cleaned).rstrip(":.")
        cand = LEAD_IN_RE.sub("", cand).strip()
        cand = TRAILING_PERIOD_RE.sub("", cand).strip()
        cand = " ".join(cand.split())
        if len(cand) >= 4:
            if len(cand) > 90:
                cand = cand[:90].rsplit(" ", 1)[0]
            return cand[0].upper() + cand[1:] if cand[0].islower() else cand
    return ""


def _raw_tables(text: str) -> list[tuple[str, list[str], list[list[str]]]]:
    lines, found, idx = text.splitlines(), [], 0
    while idx < len(lines):
        if "|" in lines[idx] and idx + 1 < len(lines) and SEP.match(lines[idx + 1]):
            heading = _table_heading(lines, idx)
            header, rows, idx = _cells(lines[idx]), [], idx + 2
            bad = len(header) < 2 or not all(header)
            while idx < len(lines) and "|" in lines[idx]:
                cells = _cells(lines[idx])
                bad |= len(cells) != len(header)
                rows.append(cells)
                idx += 1
            if not bad and rows:
                found.append((heading, header, rows))
            continue
        idx += 1
    return found


def _col_spec(
    name: str, raw_h: str, kind: str, ctype: str, label: str, unit: str, period: str | None
) -> dict:
    return dict(
        name=name,
        letter=None,
        header=raw_h,
        kind=kind,
        type=ctype,
        label=label,
        unit=unit,
        period=period,
        hidden=False,
    )


def _parse_columns(
    header: list[str], rows: list[list[str]], locale: str
) -> tuple[list[dict], list]:
    seen, cols, vals = set(RESERVED), [], []
    for idx, raw_h in enumerate(header):
        name = slug(raw_h) or f"col_{idx + 1}"
        while name in seen or name.endswith("_shown"):
            name = f"{name}_{idx + 1}"
        seen.add(name)
        cells = [r[idx] for r in rows]
        parsed = [_parse_num(c, locale) for c in cells]
        non_empty = [c for c in cells if c.strip().lower() not in MISSING]
        numeric = idx > 0 and bool(non_empty) and all(ok for _, ok, _ in parsed)
        period = extract_period(raw_h)
        label = clean_label(raw_h) or name.replace("_", " ").capitalize()
        if numeric:
            pct = "%" in raw_h or any("%" in c for c in cells)
            cur = next((cu for _, _, cu in parsed if cu), "") or next(
                (code for tok, code in CURRENCY_MAP.items() if tok in raw_h.lower()), ""
            )
            ctype = "percent" if pct else ("amount" if cur else "measure")
            cols.append(
                _col_spec(
                    name,
                    raw_h,
                    "value",
                    ctype,
                    period if (pct and period) else label,
                    cur if ctype == "amount" else "",
                    period,
                )
            )
            vals.append([v for v, _, _ in parsed])
        else:
            is_p = bool(non_empty) and all(extract_period(c) for c in non_empty)
            cols.append(
                _col_spec(name, raw_h, "label", "period" if is_p else "category", label, "", period)
            )
            vals.append([None] * len(rows))
    return cols, vals


def _rows_for(cols: list[dict], rows: list[list[str]], vals: list) -> list[dict]:
    built = []
    for r_idx, raw in enumerate(rows, 1):
        first = raw[0].strip()
        rkind = (
            "subtotal"
            if SUBTOTAL_RE.match(first)
            else ("total" if TOTAL_RE.match(first) else "data")
        )
        rec = dict(_row=r_idx, row_kind=rkind, row_group=None, row_hidden=False, row_unit=None)
        for c_idx, col in enumerate(cols):
            cell = raw[c_idx].strip()
            if col["kind"] == "label":
                rec[col["name"]] = cell
            else:
                rec[col["name"]] = vals[c_idx][r_idx - 1]
                rec[f"{col['name']}_shown"] = None if cell.lower() in MISSING else cell
        built.append(rec)
    return built


def _duckdb_bytes(table_id: str, cols: list[dict], rows: list[dict]) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "passage.duckdb")
        with duckdb.connect(path) as conn:
            write_rows(conn, table_id, cols, rows)
        with open(path, "rb") as file:
            return file.read()


def extract_tables(sources: list[dict]) -> dict[str, tuple[dict, dict, bytes]]:
    """Read Markdown tables from non-spreadsheet passages into alias -> (doc, card, duckdb)."""
    extracted: dict[str, tuple[dict, dict, bytes]] = {}
    for src_n, src in enumerate(sources, 1):
        if src.get("worksheet") or not src.get("text"):
            continue
        for heading, header, rows in _raw_tables(src["text"]):
            cols, vals = _parse_columns(
                header, rows, _detect_locale([c for r in rows for c in r[1:]])
            )
            if not any(c["kind"] == "value" for c in cols):
                continue
            built = _rows_for(cols, rows, vals)
            alias, page = f"p{len(extracted) + 1}", src.get("page_start") or 1
            title = heading or " ".join(
                (src.get("section") or f"{src['filename']} (p. {page})").split()
            )
            labels = list(dict.fromkeys(r[cols[0]["name"]] for r in built if r[cols[0]["name"]]))
            samples = [
                {k: v for k, v in r.items() if not k.endswith("_shown") and v is not None}
                for r in built[:3]
            ]
            card = dict(
                table=alias,
                worksheet="",
                region="",
                page=page,
                source_n=src_n,
                cell_range="",
                source_range="",
                section=src.get("section") or "",
                title=title,
                description=f"Passage [{src_n}] ({src['filename']}, p. {page}).",
                rows=len(built),
                columns=cols,
                groups=[],
                row_labels=labels[:BRIEF_LABELS],
                samples=samples,
                notes=[],
            )
            doc = {"_id": src.get("document_id") or f"p-{src_n}", "filename": src["filename"]}
            extracted[alias] = (doc, card, _duckdb_bytes(alias, cols, built))
    return extracted
