"""Visual answers: typed data, passages, SQL grounding, checks, design and visual state."""

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat import analysis, generation, graph, memory
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import agent as table_agent
from knowledge_assistant.tables import passages
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.tables.store import card, database
from knowledge_assistant.tables.structure import (
    Table,
    classify_unit,
    derived,
    infer_row_unit,
    records,
)
from knowledge_assistant.visualizations import answer as visual_answer
from knowledge_assistant.visualizations import design
from knowledge_assistant.visualizations.models import FigureRefused

WEB_TESTS = Path(__file__).resolve().parents[2] / "web" / "tests"
WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)
UMC_TEXT = (
    "We are one of the world's largest foundries. "
    "The following table sets forth the percentage breakdown of our wafer sales by application "
    "for the years ended December 31, 2017, 2018 and 2019:\n\n"
    "| Application | 2017 (%) | 2018 (%) | 2019 (%) |\n"
    "|---|---:|---:|---:|\n"
    "| Communication | 48.6 | 45.2 | 52.2 |\n"
    "| Consumer | 29.4 | 28.6 | 26.4 |\n"
    "| Computer | 13.1 | 16.3 | 13.6 |\n"
    "| All other | 8.9 | 9.9 | 7.8 |\n"
    "| Total | 100.0 | 100.0 | 100.0 |\n"
)


def _table11_session() -> tuple[table_agent.TableSession, dict, dict, bytes]:
    sheets = spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")
    sheet = next(s for s in sheets if s.name == "Table 1.1")
    laid = layout(sheet)
    assert laid is not None
    cols = [
        col if not col.period else type(col)(**{**col.__dict__, "type": "mixed"})
        for col in derived(laid)
    ]
    row_units = {
        r: "count"
        if any("number of" in cells[col].text.lower() for col in laid.labels if col in cells)
        else "percent"
        for r, cells in laid.rows.items()
    }
    tbl = Table(
        laid,
        "Pupil absence by type of school",
        "",
        cols,
        set(),
        {17},
        set(),
        row_units=row_units,
        confirmed=True,
    )
    db_bytes = database([tbl])
    c = card(0, tbl)
    doc = {"_id": "d-absence", "filename": WORKBOOK.name}
    session = table_agent.TableSession({}, {"a1": (doc, c, db_bytes)})
    return session, doc, c, db_bytes


def _table9_session() -> tuple[table_agent.TableSession, dict, dict, bytes]:
    sheets = spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")
    sheet = next(s for s in sheets if s.name == "Table 9")
    laid = layout(sheet)
    assert laid is not None
    cols = derived(laid)
    tbl = Table(laid, "Pupil absence by local authority", "", cols, set(), set(), set())
    db_bytes = database([tbl])
    c = card(0, tbl)
    doc = {"_id": "d-absence", "filename": WORKBOOK.name}
    session = table_agent.TableSession({}, {"a2": (doc, c, db_bytes)})
    return session, doc, c, db_bytes


def test_mixed_table_columns_and_confirmed_row_units() -> None:
    sheets = spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")
    sheet = next(s for s in sheets if s.name == "Table 1.1")
    laid = layout(sheet)
    assert laid is not None
    cols = derived(laid)
    year_cols = [col for col in cols if col.period]
    assert len(year_cols) == 5
    # Decimal or comma formatting alone does not guess percent or count.
    assert infer_row_unit("Average days missed", ["8.4"]) is None
    assert infer_row_unit("Large figure", ["1,234"]) is None
    # A confirmed table keeps missing row_units as None instead of guessing.
    confirmed = Table(
        laid,
        "Absence",
        "",
        [col if not col.period else type(col)(**{**col.__dict__, "type": "mixed"}) for col in cols],
        set(),
        {17},
        set(),
        row_units={28: "percent"},
        confirmed=True,
    )
    recs = records(confirmed)
    by_row = {r["_row"]: r["row_unit"] for r in recs}
    assert by_row[28] == "percent"
    assert by_row[39] is None


@pytest.mark.parametrize(
    ("raw", "expected_type"),
    [
        ("percent", "percent"),
        ("%", "percent"),
        ("pct", "percent"),
        ("percentage", "percent"),
        ("count", "count"),
        ("number", "count"),
        ("headcount", "count"),
        ("cases", "count"),
        ("items", "count"),
        ("people", "count"),
        ("varies by measure: count or percent", "mixed"),
        ("count or percent", "mixed"),
        ("mixed: number or percentage", "mixed"),
        ("GBP", "amount"),
        ("USD", "amount"),
        ("IDR", "amount"),
        ("EUR", "amount"),
        ("days", "measure"),
        ("percentage points", "measure"),
        ("index", "measure"),
    ],
)
def test_free_text_units_map_to_closed_types(raw: str, expected_type: str) -> None:
    col_type, _ = classify_unit(raw)
    assert col_type == expected_type


def test_passage_tables_parse_locales_keep_all_other_and_title_from_heading() -> None:
    src = {
        "document_id": "d-umc",
        "filename": "UMC.pdf",
        "page_start": 1,
        "section": "ITEM 4   INFORMATION ON THE COMPANY",
        "text": UMC_TEXT,
    }
    found = passages.extract_tables([src])
    assert list(found) == ["p1"]
    _, umc_card, umc_db = found["p1"]
    assert umc_card["rows"] == 5
    assert umc_card["title"] == "Wafer sales by application"
    val_cols = [c for c in umc_card["columns"] if c["kind"] == "value"]
    assert [c["period"] for c in val_cols] == ["2017", "2018", "2019"]
    assert all(c["type"] == "percent" for c in val_cols)

    # All other stays a data row (not a total), and positional ORDER BY 2 survives _row injection.
    ws = table_agent.Workspace({"p1": table_agent.Source(umc_db, "p1")})
    try:
        kinds = ws.run("SELECT application, row_kind FROM p1 ORDER BY _row")["rows"]
        assert dict(kinds)["All other"] == "data"
        assert dict(kinds)["Total"] == "total"
        ordered = ws.run(
            "SELECT application, c_2019 FROM p1 WHERE row_kind = 'data' ORDER BY 2 DESC LIMIT 2",
            include_row=True,
        )
        assert [r[0] for r in ordered["rows"]] == ["Communication", "Consumer"]
        assert ordered["columns"][-1] == "_row"
    finally:
        ws.close()

    id_md = (
        "### Pendapatan menurut wilayah\n\n"
        "| Wilayah | Pendapatan (IDR) | Perubahan |\n"
        "|---|---:|---:|\n"
        "| Jawa | 1.234,5 | (12,5) |\n"
        "| Sumatera | 2.500,0 | - |\n"
        "| Jumlah | 3.734,5 | (12,5) |\n"
    )
    id_tables = passages.extract_tables(
        [{"document_id": "d-id", "filename": "ID.pdf", "page_start": 2, "text": id_md}]
    )
    assert id_tables["p1"][1]["title"] == "Pendapatan menurut wilayah"
    ws_id = table_agent.Workspace({"p1": table_agent.Source(id_tables["p1"][2], "p1")})
    try:
        res = ws_id.run("SELECT wilayah, pendapatan_idr, perubahan, row_kind FROM p1 ORDER BY _row")
        assert res["rows"] == [
            ["Jawa", 1234.5, -12.5, "data"],
            ["Sumatera", 2500.0, None, "data"],
            ["Jumlah", 3734.5, -12.5, "total"],
        ]
    finally:
        ws_id.close()

    mixed_sep = "| A | B |\n|---|---|\n| X | 1,234.5 |\n| Y | 1.234,5 |\n"
    malformed = "| A | B |\n|---|---|\n| X | 1 | extra |\n"
    assert passages.extract_tables([{"filename": "Bad.pdf", "text": mixed_sep}]) == {}
    assert passages.extract_tables([{"filename": "Bad.pdf", "text": malformed}]) == {}


def test_visualize_schema_stays_compact() -> None:
    assert len(json.dumps(visual_answer.VISUALIZE_TOOL)) < 3000


async def test_grounding_oracle_rejects_literals_and_keeps_computed_sql() -> None:
    session, _, c, _ = _table11_session()
    val_col = next(col["name"] for col in c["columns"] if col.get("period") == "2018/19")
    prev_col = next(col["name"] for col in c["columns"] if col.get("period") == "2014/15")
    school_col, _, measure_col = [col["name"] for col in c["columns"] if col["kind"] == "label"][:3]
    sources: list[dict] = []
    results: dict[str, dict] = {}
    try:
        # Oracle passes with exact Table 1.1 cells I28, I39, I50 and measure-based caption.
        _, content = await visual_answer.materialize_visual(
            {
                "question": "Overall absence rate in 2018/19 by school type",
                "task": "compare",
                "sql": (
                    f"SELECT {school_col}, {val_col} FROM a1 "
                    f"WHERE {measure_col} LIKE '%Overall absence%' AND row_unit = 'percent'"
                ),
                "x": school_col,
                "y": [val_col],
            },
            session,
            sources,
            results,
        )
        assert content["form"] == "bar"
        assert content["series"][0]["cells"] == ["I50", "I39", "I28"]
        assert content["series"][0]["shown"] == ["10.1%", "5.5%", "4.0%"]
        assert content["reference_line"]["shown"] == "4.7%"
        assert "Overall absence" in content["caption"]

        # Another period produces E-cells rather than I-cells.
        _, wrong_period = await visual_answer.materialize_visual(
            {
                "question": "Overall absence 2014/15",
                "task": "compare",
                "sql": (
                    f"SELECT {school_col}, {prev_col} FROM a1 "
                    f"WHERE {measure_col} LIKE '%Overall absence%' AND row_unit = 'percent'"
                ),
                "x": school_col,
                "y": [prev_col],
            },
            session,
            sources,
            results,
        )
        assert set(wrong_period["series"][0]["cells"]) != {"I50", "I39", "I28"}

        # Computed arithmetic over real columns draws without fake cell addresses.
        _, scaled = await visual_answer.materialize_visual(
            {
                "question": "Scaled",
                "task": "compare",
                "sql": (
                    f"SELECT {school_col}, {val_col} * 100 AS scaled_val FROM a1 "
                    f"WHERE {measure_col} LIKE '%Overall absence%' AND row_unit = 'percent' "
                    "AND row_kind = 'data'"
                ),
                "x": school_col,
                "y": ["scaled_val"],
            },
            session,
            sources,
            results,
        )
        assert all(cell is None for cell in scaled["series"][0]["cells"])
        assert scaled["series"][0]["values"][0] > 500

        # Decimal expressions convert cleanly to floats instead of Missing.
        _, dec = await visual_answer.materialize_visual(
            {
                "question": "Decimal cast",
                "task": "compare",
                "sql": (
                    f"SELECT {school_col}, CAST({val_col} AS DECIMAL(10, 1)) AS dec_val FROM a1 "
                    f"WHERE {measure_col} LIKE '%Overall absence%' AND row_unit = 'percent' "
                    "AND row_kind = 'data'"
                ),
                "x": school_col,
                "y": ["dec_val"],
            },
            session,
            sources,
            results,
        )
        assert dec["series"][0]["values"] == [10.1, 5.5, 4.0]

        # Typed-in literals (both sourceless UNION and literal column under a table) are refused.
        with pytest.raises(FigureRefused, match="reads no offered table"):
            await visual_answer.materialize_visual(
                {
                    "question": "Sourceless",
                    "task": "compare",
                    "sql": (
                        "SELECT 'Revenue' AS item, 91.5::DOUBLE AS value "
                        "UNION ALL SELECT 'Cost', 12.0::DOUBLE"
                    ),
                    "x": "item",
                    "y": ["value"],
                },
                session,
                sources,
                results,
            )
        with pytest.raises(FigureRefused, match="typed literals"):
            await visual_answer.materialize_visual(
                {
                    "question": "Fake",
                    "task": "compare",
                    "sql": (
                        f"SELECT {school_col}, 4.0 AS {val_col} FROM a1 "
                        f"WHERE {measure_col} LIKE '%Overall absence%' AND row_unit = 'percent' "
                        "AND row_kind = 'data'"
                    ),
                    "x": school_col,
                    "y": [val_col],
                },
                session,
                sources,
                results,
            )
        # CASE literals and CTE constants are also refused by closed-set value provenance.
        with pytest.raises(FigureRefused, match="typed literals"):
            await visual_answer.materialize_visual(
                {
                    "question": "Case literal",
                    "task": "compare",
                    "sql": (
                        f"SELECT {school_col}, "
                        f"CASE WHEN {school_col} = 'Special schools' THEN 91.5 ELSE 1.0 END "
                        f"AS fake_val FROM a1 "
                        f"WHERE {measure_col} LIKE '%Overall absence%' AND row_unit = 'percent' "
                        "AND row_kind = 'data'"
                    ),
                    "x": school_col,
                    "y": ["fake_val"],
                },
                session,
                sources,
                results,
            )
        with pytest.raises(FigureRefused, match="typed literals"):
            await visual_answer.materialize_visual(
                {
                    "question": "CTE constant",
                    "task": "compare",
                    "sql": (
                        f"WITH v AS (SELECT 91.5::DOUBLE AS fake) "
                        f"SELECT a1.{school_col}, v.fake FROM a1, v "
                        f"WHERE a1.{measure_col} LIKE '%Overall absence%' "
                        "AND a1.row_unit = 'percent' AND a1.row_kind = 'data'"
                    ),
                    "x": school_col,
                    "y": ["fake"],
                },
                session,
                sources,
                results,
            )
        # Zeroed-column additive constants, GREATEST, scalar literals and SUM(const) are refused.
        for bad_expr in (
            f"{val_col} * 0 + 91.5",
            f"{val_col} * 0",
            f"GREATEST({val_col}, 91.5)",
            "(SELECT 91.5)",
        ):
            with pytest.raises(FigureRefused, match="typed literals"):
                await visual_answer.materialize_visual(
                    {
                        "question": "Injected literal",
                        "task": "compare",
                        "sql": (
                            f"SELECT {school_col}, {bad_expr} AS fake FROM a1 "
                            f"WHERE {measure_col} LIKE '%Overall absence%' "
                            "AND row_unit = 'percent' AND row_kind = 'data'"
                        ),
                        "x": school_col,
                        "y": ["fake"],
                    },
                    session,
                    sources,
                    results,
                )
        # COUNT(*), window shares and scalar-subquery shares over offered tables draw cleanly.
        _, cnt = await visual_answer.materialize_visual(
            {
                "question": "Rows per school type",
                "task": "compare",
                "sql": (
                    f"SELECT {school_col}, COUNT(*) AS n FROM a1 WHERE row_kind = 'data' GROUP BY 1"
                ),
                "x": school_col,
                "y": ["n"],
            },
            session,
            sources,
            results,
        )
        assert cnt["form"] == "bar"
        assert all(v >= 1 for v in cnt["series"][0]["values"])
        for share_expr in (
            f"{val_col} / SUM({val_col}) OVER ()",
            (
                f"{val_col} / (SELECT SUM({val_col}) FROM a1 "
                f"WHERE {measure_col} = 'Overall absence' AND row_kind = 'data')"
            ),
        ):
            _, sh = await visual_answer.materialize_visual(
                {
                    "question": "Share of total",
                    "task": "compare",
                    "sql": (
                        f"SELECT {school_col}, {share_expr} AS share FROM a1 "
                        f"WHERE {measure_col} = 'Overall absence' AND row_kind = 'data'"
                    ),
                    "x": school_col,
                    "y": ["share"],
                },
                session,
                sources,
                results,
            )
            assert sh["form"] == "bar"
            assert abs(sum(sh["series"][0]["values"]) - 1.0) < 0.01
        if os.environ.get("UPDATE_FIXTURES"):
            (WEB_TESTS / "visual-bar.json").write_text(
                json.dumps(content, indent=2) + "\n", "utf-8", newline="\n"
            )
    finally:
        await session.close()


async def test_one_row_multi_column_compare_and_compact_vertical_table() -> None:
    session, _, c, _ = _table9_session()
    area_col = next(col["name"] for col in c["columns"] if col["letter"] == "D")
    pct_cols = [col["name"] for col in c["columns"] if col["letter"] in {"G", "N", "U"}]
    darl_cols = [col["name"] for col in c["columns"] if col["letter"] in {"I", "J", "AD", "AE"}]
    sources: list[dict] = []
    results: dict[str, dict] = {}
    try:
        # One row with multiple compatible value columns draws those columns as bars with cells.
        _, eng = await visual_answer.materialize_visual(
            {
                "question": "England school types 2018/19",
                "task": "compare",
                "sql": (
                    f"SELECT {area_col}, {', '.join(pct_cols)} FROM a2 "
                    f"WHERE {area_col} LIKE 'ENGLAND%'"
                ),
                "x": area_col,
                "y": pct_cols,
            },
            session,
            sources,
            results,
        )
        assert eng["form"] == "bar"
        assert len(eng["items"]) == 3
        assert all(cell is not None for cell in eng["series"][0]["cells"])
        assert "(5)" not in eng["caption"]
        assert "ENGLAND" in eng["caption"]
        assert "Authorised absence" in eng["caption"]

        # One row with 4 value columns pivots vertically without repeating the subject row.
        _, darl = await visual_answer.materialize_visual(
            {
                "question": "Darlington persistent absentees",
                "task": "table",
                "sql": (
                    f"SELECT {area_col}, {', '.join(darl_cols)} FROM a2 "
                    f"WHERE {area_col} = 'Darlington'"
                ),
                "x": area_col,
                "y": darl_cols,
            },
            session,
            sources,
            results,
        )
        assert darl["form"] == "table"
        assert len(darl["columns"]) == 2
        assert len(darl["rows"]) == len(darl_cols)
        assert darl["columns"][1]["label"] == "Darlington"
        flat_cells = {c.get("cell") for c in darl["columns"] if c.get("cell")} | {
            cell for row in darl["rows"] for cell in row["cells"] if cell
        }
        assert {"D14", "AD14", "AE14"} <= flat_cells

        # Single-row, single-column filter offers the row's compatible columns first.
        with pytest.raises(FigureRefused, match="Compare other"):
            await visual_answer.materialize_visual(
                {
                    "question": "England primary only",
                    "task": "compare",
                    "sql": (
                        f"SELECT {area_col}, {pct_cols[0]} FROM a2 WHERE {area_col} LIKE 'ENGLAND%'"
                    ),
                    "x": area_col,
                    "y": [pct_cols[0]],
                },
                session,
                sources,
                results,
            )
    finally:
        await session.close()


async def test_semantic_checks_units_totals_breakdowns_trends_and_deduped_citations() -> None:
    session, doc, c, db_bytes = _table11_session()
    cols_by_p = {col["period"]: col["name"] for col in c["columns"] if col.get("period")}
    school_col, count_col, measure_col = [
        col["name"] for col in c["columns"] if col["kind"] == "label"
    ][:3]
    val_col = cols_by_p["2018/19"]
    sources: list[dict] = []
    results: dict[str, dict] = {}
    try:
        # Mixed units are refused.
        with pytest.raises(FigureRefused, match="mixes units"):
            await visual_answer.materialize_visual(
                {
                    "question": "All rows for primary",
                    "task": "compare",
                    "sql": (
                        f"SELECT {measure_col}, {val_col} FROM a1 "
                        f"WHERE {school_col} LIKE '%primary%'"
                    ),
                    "x": measure_col,
                    "y": [val_col],
                },
                session,
                sources,
                results,
            )

        # Incomparable count measures (3.9M enrolments vs 16.7k schools) suggest table/stat tiles.
        with pytest.raises(FigureRefused, match="incomparable"):
            await visual_answer.materialize_visual(
                {
                    "question": "Primary counts",
                    "task": "compare",
                    "sql": (
                        f"SELECT {count_col}, {val_col} FROM a1 "
                        f"WHERE {school_col} = 'State-funded primary schools' "
                        "AND row_unit = 'count'"
                    ),
                    "x": count_col,
                    "y": [val_col],
                },
                session,
                sources,
                results,
            )

        # Breakdown without a total row labels the sum of shown parts rather than a total.
        _, brk = await visual_answer.materialize_visual(
            {
                "question": "Special schools breakdown",
                "task": "breakdown",
                "sql": (
                    f"SELECT {measure_col}, {val_col} FROM a1 "
                    f"WHERE {school_col} = 'Special schools' "
                    f"AND {measure_col} IN ('Authorised absence', 'Unauthorised absence')"
                ),
                "x": measure_col,
                "y": [val_col],
            },
            session,
            sources,
            results,
        )
        assert "Special schools" in brk["caption"]
        assert "Sum of shown parts: 10.1%" in brk["caption"]
        assert "Total" not in brk["caption"]
        assert any("Sum of shown parts: 10.1%" in f for f in brk["facts"])

        # Filtered multi-row tables caption with constant subject and period.
        _, sp_tbl = await visual_answer.materialize_visual(
            {
                "question": "Special schools breakdown table",
                "task": "table",
                "sql": (
                    f"SELECT {measure_col}, {val_col} FROM a1 "
                    f"WHERE {school_col} = 'Special schools' "
                    f"AND {measure_col} IN ('Authorised absence', 'Unauthorised absence')"
                ),
                "x": measure_col,
                "y": [val_col],
            },
            session,
            sources,
            results,
        )
        assert "Special schools" in sp_tbl["caption"]
        assert "2018/19" in sp_tbl["caption"]
        assert "Pupil absence by type of school" not in sp_tbl["caption"]

        # Explicit include: "totals" keeps the total row regardless of question language.
        _, with_tot = await visual_answer.materialize_visual(
            {
                "question": "Bandingkan semua sekolah",
                "task": "compare",
                "sql": (
                    f"SELECT {school_col}, {val_col} FROM a1 "
                    f"WHERE {measure_col} = 'Overall absence' AND row_unit = 'percent'"
                ),
                "x": school_col,
                "y": [val_col],
                "include": "totals",
            },
            session,
            sources,
            results,
        )
        assert len(with_tot["items"]) == 4

        # Trend skipping intermediate periods and non-period trends are both refused.
        with pytest.raises(FigureRefused, match="2015/16.*2016/17.*2017/18"):
            await visual_answer.materialize_visual(
                {
                    "question": "Trend 2014/15 to 2018/19",
                    "task": "trend",
                    "sql": (
                        f"SELECT {school_col}, {cols_by_p['2014/15']}, {val_col} FROM a1 "
                        f"WHERE {measure_col} = 'Overall absence' AND row_unit = 'percent'"
                    ),
                    "x": school_col,
                    "y": [cols_by_p["2014/15"], val_col],
                },
                session,
                sources,
                results,
            )
        with pytest.raises(FigureRefused, match="must be periods"):
            await visual_answer.materialize_visual(
                {
                    "question": "Category trend",
                    "task": "trend",
                    "sql": (
                        f"SELECT {school_col}, {val_col} FROM a1 "
                        f"WHERE {measure_col} = 'Overall absence' AND row_unit = 'percent' "
                        "AND row_kind = 'data'"
                    ),
                    "x": school_col,
                    "y": [val_col],
                },
                session,
                sources,
                results,
            )

        # Focus missing suggests closest labels, and invalid share sum suggests compare.
        with pytest.raises(FigureRefused, match="Available"):
            await visual_answer.materialize_visual(
                {
                    "question": "Focus missing",
                    "task": "compare",
                    "sql": (
                        f"SELECT {school_col}, {val_col} FROM a1 "
                        f"WHERE {measure_col} = 'Overall absence' AND row_unit = 'percent'"
                    ),
                    "x": school_col,
                    "y": [val_col],
                    "focus": ["Grammar schools"],
                },
                session,
                sources,
                results,
            )
        with pytest.raises(FigureRefused, match="Use compare"):
            await visual_answer.materialize_visual(
                {
                    "question": "Share of absence",
                    "task": "share",
                    "sql": (
                        f"SELECT {school_col}, {val_col} FROM a1 "
                        f"WHERE {measure_col} = 'Overall absence' AND row_unit = 'percent'"
                    ),
                    "x": school_col,
                    "y": [val_col],
                },
                session,
                sources,
                results,
            )

        # Two overview queries over Table 1.1 reuse one citation card instead of duplicating it.
        await session._workspace_ready()
        session._inline.clear()
        existing = [
            {
                "document_id": str(doc["_id"]),
                "filename": doc["filename"],
                "worksheet": "Table 1.1",
                "page_start": 2,
                "page_end": 2,
                "text": "Table 1.1 context",
            }
        ]
        all_y = [col["name"] for col in c["columns"] if col.get("period")]
        _, ov = await visual_answer.materialize_visual(
            {
                "question": "Absence dashboard",
                "views": [
                    {
                        "question": "National trend",
                        "task": "trend",
                        "sql": (
                            f"SELECT {school_col}, {', '.join(all_y)} FROM a1 "
                            f"WHERE {measure_col} = 'Overall absence' AND row_kind = 'total'"
                        ),
                        "x": school_col,
                        "y": all_y,
                        "include": "totals",
                        "title": "National overall absence",
                    },
                    {
                        "question": "School types 2018/19",
                        "task": "compare",
                        "sql": (
                            f"SELECT {school_col}, {val_col} FROM a1 "
                            f"WHERE {measure_col} = 'Overall absence' AND row_kind = 'data'"
                        ),
                        "x": school_col,
                        "y": [val_col],
                        "title": "By school type, 2018/19",
                    },
                ],
            },
            session,
            existing,
            results,
        )
        assert len(existing) == 1
        assert ov["sources"] == [1]
        assert "Verified SQL" in existing[0]["text"]
        assert existing[0].get("table") == c["table"]
        assert ov["views"][0]["form"] == "stat"
        assert ov["views"][0]["stat"]["shown"] == "4.7%"
        assert ov["views"][1]["form"] == "line"
        assert "by school type" not in ov["views"][1]["title"].lower()

        # Single-item filter on a mixed table suggests breakdown without bogus mixed columns.
        with pytest.raises(FigureRefused) as one_item_err:
            await visual_answer.materialize_visual(
                {
                    "question": "Only special schools",
                    "task": "compare",
                    "sql": (
                        f"SELECT {school_col}, {val_col} FROM a1 "
                        f"WHERE {measure_col} = 'Overall absence' "
                        f"AND {school_col} = 'Special schools'"
                    ),
                    "x": school_col,
                    "y": [val_col],
                },
                session,
                sources,
                results,
            )
        assert "task: 'breakdown'" in str(one_item_err.value)
        assert "Compare other mixed" not in str(one_item_err.value)

        # Overview stat tiles keep their specific measure label over broader scope.
        _, stat_ov = await visual_answer.materialize_visual(
            {
                "question": "Primary counts",
                "views": [
                    {
                        "question": "Number of schools",
                        "task": "compare",
                        "sql": (
                            f"SELECT {count_col}, {val_col} FROM a1 "
                            f"WHERE {school_col} = 'State-funded primary schools' "
                            f"AND {count_col} LIKE 'Number of schools%'"
                        ),
                        "x": count_col,
                        "y": [val_col],
                    },
                    {
                        "question": "Number of pupil enrolments",
                        "task": "compare",
                        "sql": (
                            f"SELECT {count_col}, {val_col} FROM a1 "
                            f"WHERE {school_col} = 'State-funded primary schools' "
                            f"AND {count_col} LIKE 'Number of pupil%'"
                        ),
                        "x": count_col,
                        "y": [val_col],
                    },
                ],
            },
            session,
            sources,
            results,
        )
        stat_labels = [v["stat"]["label"] for v in stat_ov["views"]]
        assert stat_labels[0] != stat_labels[1]
        assert all("State-funded primary" not in lbl for lbl in stat_labels)

        # Text columns tagged kind=value still distinguish stat tiles when x is school_type.
        c_val = {
            **c,
            "columns": [
                {**col, "kind": "value", "type": "mixed"} if col["name"] == count_col else col
                for col in c["columns"]
            ],
        }
        val_session = table_agent.TableSession({}, {"a1": (doc, c_val, db_bytes)})
        try:
            _, count_ov = await visual_answer.materialize_visual(
                {
                    "question": "Primary counts by school_type",
                    "views": [
                        {
                            "question": "Number of schools",
                            "task": "table",
                            "sql": (
                                f"SELECT {school_col}, {val_col} FROM a1 "
                                f"WHERE {school_col} = 'State-funded primary schools' "
                                f"AND {count_col} LIKE 'Number of schools%'"
                            ),
                            "x": school_col,
                            "y": [val_col],
                        },
                        {
                            "question": "Number of enrolments",
                            "task": "table",
                            "sql": (
                                f"SELECT {school_col}, {val_col} FROM a1 "
                                f"WHERE {school_col} = 'State-funded primary schools' "
                                f"AND {count_col} LIKE 'Number of pupil%'"
                            ),
                            "x": school_col,
                            "y": [val_col],
                        },
                    ],
                },
                val_session,
                sources,
                results,
            )
            labels = [v["stat"]["label"] for v in count_ov["views"]]
            assert labels == ["Number of schools", "Number of pupil enrolments"]

            # Identical stat tile labels with no distinguishing text column are refused.
            with pytest.raises(FigureRefused, match="share the same label"):
                await visual_answer.materialize_visual(
                    {
                        "question": "Duplicate stats",
                        "views": [
                            {
                                "question": "First",
                                "task": "table",
                                "sql": (
                                    f"SELECT {school_col}, {val_col} FROM a1 "
                                    f"WHERE {school_col} = 'State-funded primary schools' "
                                    f"AND {count_col} LIKE 'Number of schools%'"
                                ),
                                "x": school_col,
                                "y": [val_col],
                            },
                            {
                                "question": "Second",
                                "task": "table",
                                "sql": (
                                    f"SELECT {school_col}, {val_col} FROM a1 "
                                    f"WHERE {school_col} = 'State-funded primary schools' "
                                    f"AND {count_col} LIKE 'Number of schools%'"
                                ),
                                "x": school_col,
                                "y": [val_col],
                            },
                        ],
                    },
                    val_session,
                    sources,
                    results,
                )
        finally:
            await val_session.close()

        # Two stacked tables on the same worksheet get distinct citations when keyed by table id.
        c2 = {**c, "table": "t1"}
        stacked_sources: list[dict] = []
        s1 = table_agent._source(
            doc, c, "SELECT 1", {"columns": ["x"], "rows": [[1]], "truncated": False}
        )
        s2 = table_agent._source(
            doc, c2, "SELECT 1", {"columns": ["x"], "rows": [[1]], "truncated": False}
        )
        stacked_sources.append(s1)
        assert table_agent._matching_source(stacked_sources, str(doc["_id"]), c) == 1
        assert table_agent._matching_source(stacked_sources, str(doc["_id"]), c2) is None
        stacked_sources.append(s2)
        assert table_agent._matching_source(stacked_sources, str(doc["_id"]), c2) == 2

        # Follow-up source merge deduplicates sheets across turns.
        merged = graph._merge_selected_sources(
            existing,
            {
                "sources": [
                    {
                        "document_id": str(doc["_id"]),
                        "filename": doc["filename"],
                        "worksheet": "Table 1.1",
                        "text": "Query result",
                    }
                ]
            },
        )
        assert len(merged) == 1
    finally:
        await session.close()


async def test_passages_overviews_and_title_grounding() -> None:
    umc_src = {
        "document_id": "d-umc",
        "filename": "UMC annual report 2019 - page 24.pdf",
        "page_start": 1,
        "page_end": 1,
        "section": "ITEM 4 INFORMATION ON THE COMPANY",
        "text": UMC_TEXT,
    }
    p_tables = passages.extract_tables([umc_src])
    session = table_agent.TableSession({}, p_tables)
    sources = [umc_src]
    results: dict[str, dict] = {}
    try:
        cols = [c["name"] for c in p_tables["p1"][1]["columns"]]
        _, stacked = await visual_answer.materialize_visual(
            {
                "question": "UMC wafer sales by application 2017-2019",
                "task": "share",
                "sql": f"SELECT {cols[0]}, {cols[1]}, {cols[2]}, {cols[3]} FROM p1",
                "x": cols[0],
                "y": cols[1:4],
            },
            session,
            sources,
            results,
        )
        assert stacked["form"] == "stacked_bar"
        assert "Total" not in [it["label"] for it in stacked["items"]]
        assert stacked["items"][-1]["label"] == "All other"
        assert "Wafer sales by application" in stacked["caption"]
        assert "2017–2019" in stacked["caption"]

        _, bar_2019 = await visual_answer.materialize_visual(
            {
                "question": "Only 2019, largest first",
                "task": "compare",
                "sql": f"SELECT {cols[0]}, {cols[3]} FROM p1",
                "x": cols[0],
                "y": [cols[3]],
            },
            session,
            sources,
            results,
            current_visual=stacked["state"],
        )
        assert bar_2019["form"] == "bar"
        assert [it["label"] for it in bar_2019["items"]] == [
            "Communication",
            "Consumer",
            "Computer",
            "All other",
        ]

        comm_sql = f"SELECT {cols[0]}, {cols[3]} FROM p1 WHERE {cols[0]} = 'Communication'"
        with pytest.raises(FigureRefused, match="99"):
            await visual_answer.materialize_visual(
                {
                    "question": "UMC overview",
                    "views": [
                        {
                            "question": "Communication 2019",
                            "task": "compare",
                            "sql": comm_sql,
                            "x": cols[0],
                            "y": [cols[3]],
                            "title": "Communication reached 99%",
                        },
                        {
                            "question": "All applications 2019",
                            "task": "compare",
                            "sql": f"SELECT {cols[0]}, {cols[3]} FROM p1",
                            "x": cols[0],
                            "y": [cols[3]],
                            "title": "2019 share by application",
                        },
                    ],
                },
                session,
                sources,
                results,
            )
    finally:
        await session.close()


def test_design_forms_aligned_axes_footnotes_and_untraceable_commas() -> None:
    vi = design.ViewInput(
        "compare",
        None,
        "School type",
        "category",
        "Overall absence rate",
        "percent",
        "",
        "2014/15 vs 2018/19",
        "[1] Absence.xlsx, Table 1.1",
        [{"label": "Primary (1)", "row": 1}, {"label": "Special", "row": 2}],
        [
            {
                "name": "2014/15",
                "values": [4.0, 9.4],
                "shown": ["4.0", "9.4"],
                "cells": ["E28", "E50"],
            },
            {
                "name": "2018/19",
                "values": [4.0, 10.1],
                "shown": ["4.0", "10.1"],
                "cells": ["I28", "I50"],
            },
        ],
        True,
        [],
        None,
        [],
    )
    dumbbell, _, _ = design.compile_view(vi)
    assert dumbbell["form"] == "dumbbell"
    assert dumbbell["items"][0]["label"] in {"Primary", "Special"}
    assert "(1)" not in json.dumps(dumbbell["items"])

    # Small multiples compute aligned y_range and interval per panel on the server.
    sm_vi = design.ViewInput(
        "trend",
        None,
        "Year",
        "period",
        "Absence rate",
        "percent",
        "",
        "2014/15-2018/19",
        "[1] Doc",
        [
            {"label": p, "row": i}
            for i, p in enumerate(["2014/15", "2015/16", "2016/17", "2017/18", "2018/19"])
        ],
        [
            {
                "name": "Primary",
                "values": [4.0, 4.0, 4.0, 4.2, 4.0],
                "shown": ["4.0", "4.0", "4.0", "4.2", "4.0"],
                "cells": [None] * 5,
            },
            {
                "name": "Special",
                "values": [9.4, 9.1, 9.7, 10.2, 10.1],
                "shown": ["9.4", "9.1", "9.7", "10.2", "10.1"],
                "cells": [None] * 5,
            },
        ],
        False,
        [],
        None,
        [],
    )
    sm, facts, _ = design.compile_view(sm_vi)
    assert sm["form"] == "small_multiples"
    assert sm["show_legend"] is False
    assert sm["series_y_axes"] is not None
    assert len(sm["series_y_axes"]) == 2
    for lo, hi, step in sm["series_y_axes"]:
        assert abs(round((hi - lo) / step) * step - (hi - lo)) < 1e-5
    assert any("+0.7 pp" in f for f in facts)

    # Decimal commas like 10,1 normalize to 10.1 instead of flagging 101 as untraceable.
    assert (
        visual_answer.untraceable_numbers(
            "Tingkat ketidakhadiran sekolah luar biasa mencapai 10,1%.",
            "Ketidakhadiran",
            sm,
            [],
        )
        == []
    )
    assert visual_answer.untraceable_numbers(
        "Special schools rose to 10.1% while imaginary group hit 42.9%.",
        "Absence trend",
        sm,
        [],
    ) == ["42.9"]


def test_visual_state_in_history_and_record_based_prior_visual_check() -> None:
    msg = {
        "_id": ObjectId(),
        "role": "assistant",
        "status": "completed",
        "content": "Special schools had the highest absence rate at 10.1% [1].",
        "citations": [{"filename": "Absence.xlsx"}],
        "visualization": {
            "title": "Overall absence rate by school type, 2018/19",
            "activities": [
                {
                    "id": "a1",
                    "content": {
                        "state": {
                            "task": "compare",
                            "sql": "SELECT school_type, y2018 FROM a1",
                            "x": "school_type",
                            "y": ["y2018"],
                            "form": "bar",
                            "items": ["Special schools", "Secondary", "Primary"],
                        }
                    },
                }
            ],
        },
    }
    role, text = memory.context_message(msg)
    assert role == "ai"
    assert "SELECT school_type, y2018 FROM a1" in text
    # Prior visual detection uses the loaded state flag, never text matching in history.
    assert (
        analysis._has_prior_visual({"history": [(role, text)], "has_prior_visual": False}) is False
    )
    assert analysis._has_prior_visual({"has_prior_visual": True}) is True
    assert analysis._has_prior_visual({"visualization_context": {"id": "v1"}}) is True


async def test_visualize_gets_one_retry_then_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    session, doc, c, db_bytes = _table11_session()
    bad_args = {
        "question": "Bad query",
        "task": "compare",
        "sql": "SELECT nonexistent FROM a1",
        "x": "nonexistent",
        "y": ["nonexistent"],
    }
    turns = iter(
        [
            AIMessageChunk(
                content="", tool_calls=[{"name": "Visualize", "id": "c1", "args": bad_args}]
            ),
            AIMessageChunk(
                content="", tool_calls=[{"name": "Visualize", "id": "c2", "args": bad_args}]
            ),
            AIMessageChunk(content="The requested column is not present in Table 1.1."),
        ]
    )
    tool_replies: list[str] = []

    class Model:
        def bind_tools(self, *_: object, **__: object) -> Self:
            return self

        async def astream(self, prompt: list) -> AsyncIterator[AIMessageChunk]:
            if prompt and prompt[-1].type == "tool":
                tool_replies.append(prompt[-1].content)
            yield next(turns)

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Model())
    monkeypatch.setattr(generation, "guidance", AsyncMock(return_value=""))
    state = {
        "question": "Chart missing column",
        "analysis": SimpleNamespace(intent="knowledge", question="Chart missing column"),
        "sources": [{"filename": doc["filename"], "worksheet": "Table 1.1", "text": "x"}],
        "table_candidates": {},
        "passage_tables": {"a1": (doc, c, db_bytes)},
        "ui_available": True,
    }
    result = await generation.respond(state, "Answer.", "low", lambda _: None)
    assert result["visualization"] is None
    assert len(tool_replies) == 2
    assert "Visual refused:" in tool_replies[0]
    assert "Stop retrying" in tool_replies[1]
    await session.close()


async def test_visual_followup_routing_literal_question_and_single_context_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A visual follow-up skips evidence review/refinement and keeps the user's literal question.
    vis_state = {
        "question": "Show only special schools and sort largest first",
        "analysis": SimpleNamespace(
            intent="knowledge",
            question="Sort individual special schools by absence rate",
            follows_visual=True,
            visualization_requested=True,
            language="en",
            scope="single",
            query_count=1,
            queries=["special schools"],
        ),
        "current_visual": {"task": "compare", "sql": "SELECT school_type, c_2018 FROM a1"},
    }
    assert graph.route_after_retrieve(vis_state) == "generate"
    assert graph.route_after_retrieve({**vis_state, "current_visual": None}) == "review_evidence"
    ctx = generation._answer_context(vis_state, {}, False)
    assert ctx["resolved_question"] == "Show only special schools and sort largest first"
    assert ctx["current_visual"] == vis_state["current_visual"]

    # Graph prepare loads the latest visual context once and analyze reuses it.
    calls = 0

    async def fake_context(*_: object, **__: object) -> dict:
        nonlocal calls
        calls += 1
        return {
            "id": "v1",
            "visualization": {
                "title": "Absence",
                "activities": [{"content": {"state": {"task": "compare"}}}],
            },
        }

    room_id = str(ObjectId())
    monkeypatch.setattr(graph, "get_stream_writer", lambda: lambda _: None)
    monkeypatch.setattr(graph, "recall", AsyncMock(return_value=("", [("human", "Compare")])))
    monkeypatch.setattr(graph, "space_catalog", AsyncMock(return_value={}))
    monkeypatch.setattr(graph.visuals, "context", fake_context)
    monkeypatch.setattr(
        graph,
        "analyze_question",
        AsyncMock(
            return_value=SimpleNamespace(
                intent="knowledge",
                follows_visual=True,
                question="Show special",
                in_scope=True,
                unsafe=False,
                memory_action="none",
                memory_ids=[],
            )
        ),
    )
    base_state = {
        "chatroom_id": room_id,
        "context_memory": {},
        "space_ids": ["s1"],
        "user": {"id": "u1"},
        "question": "Show special",
    }
    prepared = await graph.prepare(base_state)
    analyzed = await graph.analyze({**base_state, **prepared})
    assert calls == 1
    assert analyzed["current_visual"] == {"task": "compare"}
