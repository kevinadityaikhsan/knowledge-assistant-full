"""Unified BuildVisual engine and grounded agent loop across Excel, DuckDB SQL and passages."""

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

from knowledge_assistant.chat import generation
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import agent as table_agent
from knowledge_assistant.tables import sandbox
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.tables.store import card, database
from knowledge_assistant.tables.structure import Column, Table, derived
from knowledge_assistant.visualizations import visual
from knowledge_assistant.visualizations.models import FigureRefused

WEB_TESTS = Path(__file__).resolve().parents[2] / "web" / "tests"
WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)

SCHOOL_RESULT = {
    "mode": "stored",
    "filename": "Pupil absence tables - England 2018-2019.xlsx",
    "worksheet": "Table 1.1",
    "columns": [
        {"name": "_row", "stored": "_row", "kind": "row", "header": ""},
        {
            "name": "school_type",
            "stored": "column_b",
            "kind": "label",
            "header": "School type",
            "letter": "B",
            "unit": "",
            "hidden": False,
        },
        {
            "name": "measure",
            "stored": "column_d",
            "kind": "label",
            "header": "Measure",
            "letter": "D",
            "unit": "",
            "hidden": False,
        },
        {
            "name": "y2014",
            "stored": "y2014",
            "kind": "value",
            "header": "Six half terms / 2014/15",
            "letter": "E",
            "unit": "varies by measure: count or percent",
            "hidden": False,
        },
        {
            "name": "y2014_shown",
            "stored": "y2014_shown",
            "kind": "shown",
            "header": "Six half terms / 2014/15",
            "letter": "E",
            "unit": "",
            "hidden": False,
        },
        {
            "name": "y2016",
            "stored": "y2016",
            "kind": "value",
            "header": "Six half terms / 2016/17",
            "letter": "G",
            "unit": "varies by measure: count or percent",
            "hidden": False,
        },
        {
            "name": "y2016_shown",
            "stored": "y2016_shown",
            "kind": "shown",
            "header": "Six half terms / 2016/17",
            "letter": "G",
            "unit": "",
            "hidden": False,
        },
        {
            "name": "y2018",
            "stored": "y2018",
            "kind": "value",
            "header": "Six half terms / 2018/19",
            "letter": "I",
            "unit": "varies by measure: count or percent",
            "hidden": False,
        },
        {
            "name": "y2018_shown",
            "stored": "y2018_shown",
            "kind": "shown",
            "header": "Six half terms / 2018/19",
            "letter": "I",
            "unit": "",
            "hidden": False,
        },
    ],
    "rows": [
        [
            28,
            "State-funded primary",
            "Overall absence percentage",
            4.0,
            "4.0",
            4.0,
            "4.0",
            4.0,
            "4.0",
        ],
        [
            39,
            "State-funded secondary",
            "Overall absence percentage",
            5.3,
            "5.3",
            5.4,
            "5.4",
            5.5,
            "5.5",
        ],
        [50, "Special schools", "Overall absence percentage", 9.4, "9.4", 9.7, "9.7", 10.1, "10.1"],
        [17, "Total", "Overall absence percentage", 4.6, "4.6", 4.7, "4.7", 4.7, "4.7"],
        [61, "Hidden school", "Overall absence percentage", 6.2, "6.2", 6.1, "6.1", 6.0, "6.0"],
    ],
    "truncated": False,
    "limit": None,
    "row_meta": {
        "28": {"kind": "data", "hidden": False},
        "39": {"kind": "data", "hidden": False},
        "50": {"kind": "data", "hidden": False},
        "17": {"kind": "total", "hidden": False},
        "61": {"kind": "data", "hidden": True},
    },
}

SCHOOL_SOURCE = {
    "document_id": "d-school",
    "filename": "Pupil absence tables - England 2018-2019.xlsx",
    "worksheet": "Table 1.1",
    "page_start": 2,
    "page_end": 2,
    "result_key": "q1",
    "text": "Verified SQL over Table 1.1.",
}

COMPUTED_RESULT = {
    "mode": "computed",
    "sql": "SELECT row_group, count(*) AS authorities FROM a1 GROUP BY row_group",
    "filename": "Pupil absence tables - England 2018-2019.xlsx",
    "worksheet": "Table 9",
    "columns": [
        {
            "name": "row_group",
            "stored": None,
            "kind": "label",
            "header": "Region",
            "letter": None,
            "unit": "",
            "hidden": False,
        },
        {
            "name": "authorities",
            "stored": None,
            "kind": "value",
            "header": "Authorities",
            "letter": None,
            "unit": "",
            "hidden": False,
        },
    ],
    "rows": [["NORTH EAST", 12], ["LONDON", 33], ["NORTH WEST", 23]],
    "truncated": False,
    "limit": None,
    "row_meta": {},
}

COMPUTED_SOURCE = {
    "document_id": "d-school",
    "filename": "Pupil absence tables - England 2018-2019.xlsx",
    "worksheet": "Table 9",
    "page_start": 9,
    "page_end": 9,
    "result_key": "q2",
    "text": "Verified SQL aggregate over Table 9.",
}

UMC_PASSAGE = {
    "document_id": "d-umc",
    "filename": "UMC 2019 Annual Report.pdf",
    "page_start": 12,
    "page_end": 12,
    "section": "Sales by Application",
    "text": (
        "# Wafer Sales by Application\n\n"
        "| Application | 2017 | 2018 | 2019 |\n"
        "|---|---|---|---|\n"
        "| Communication | 46% | 45% | 53% |\n"
        "| Consumer | 28% | 29% | 25% |\n"
        "| Computer | 15% | 14% | 13% |\n"
        "| Others | 11% | 12% | 9% |\n"
    ),
}


def _sync_fixture(name: str, content: dict) -> None:
    path = WEB_TESTS / name
    if os.environ.get("UPDATE_FIXTURES") or not path.exists():
        path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8", newline="\n")
    assert json.loads(path.read_text(encoding="utf-8")) == content


def test_stored_excel_bar_line_table_and_unit_normalization() -> None:
    sources = [SCHOOL_SOURCE]
    results = {"q1": SCHOOL_RESULT}

    bar = visual.materialize(
        {
            "title": "Overall absence rate by school type (2018/19)",
            "subtitle": "Six half terms",
            "blocks": [
                {
                    "kind": "bar",
                    "source": 1,
                    "category": "school_type",
                    "values": ["y2018_shown"],
                    "sort": "largest",
                    "highlight": "Special schools",
                    "baseline": "Total",
                }
            ],
        },
        sources,
        results,
    )
    block = bar["blocks"][0]
    assert block["provenance"] == "cells" and block["unit"] == "%"
    assert [c["label"] for c in block["categories"]] == [
        "Special schools",
        "State-funded secondary",
        "Total",
        "State-funded primary",
    ]
    assert block["series"][0]["cells"] == ["I50", "I39", "I17", "I28"]
    assert block["baseline"] == "Total" and block["highlight"] == "Special schools"
    assert "Includes total or subtotal rows." in bar["caveats"]
    assert "Leaves out rows the workbook hides." in bar["caveats"]
    _sync_fixture("visual-bar.json", bar)

    line = visual.materialize(
        {
            "title": "Overall absence trend across school types (2014/15 to 2018/19)",
            "blocks": [
                {
                    "kind": "line",
                    "source": 1,
                    "category": "school_type",
                    "values": ["y2014", "y2016", "y2018"],
                    "baseline": "Total",
                }
            ],
        },
        sources,
        results,
    )
    lblock = line["blocks"][0]
    assert lblock["periods"] == ["2014/15", "2016/17", "2018/19"]
    assert lblock["unit"] == "%" and lblock["baseline"] == "Total"
    special = next(item for item in lblock["lines"] if item["name"] == "Special schools")
    assert special["delta_text"] == "+0.7 pp" and special["direction"] == "up"
    _sync_fixture("visual-line.json", line)

    table = visual.materialize(
        {
            "title": "Overall absence rates by school type",
            "blocks": [
                {
                    "kind": "table",
                    "source": 1,
                    "columns": ["_row", "school_type", "y2014", "y2018"],
                }
            ],
        },
        sources,
        results,
    )
    tblock = table["blocks"][0]
    assert [c["name"] for c in tblock["columns"]] == ["School type", "2014/15", "2018/19"]
    assert len(tblock["rows"]) == 3
    _sync_fixture("visual-table.json", table)


def test_where_rows_limit_and_computed_sql_binding() -> None:
    sources = [SCHOOL_SOURCE, COMPUTED_SOURCE]
    results = {"q1": SCHOOL_RESULT, "q2": COMPUTED_RESULT}

    sliced = visual.materialize(
        {
            "title": "Top two school types",
            "blocks": [
                {
                    "kind": "bar",
                    "source": 1,
                    "category": "school_type",
                    "values": ["y2018"],
                    "where": {"measure": "Overall absence percentage"},
                    "sort": "largest",
                    "limit": 2,
                }
            ],
        },
        sources,
        results,
    )
    assert [c["label"] for c in sliced["blocks"][0]["categories"]] == [
        "Special schools",
        "State-funded secondary",
    ]

    sql_bar = visual.materialize(
        {
            "title": "Local authorities by region",
            "blocks": [
                {
                    "kind": "bar",
                    "source": 2,
                    "category": "row_group",
                    "values": ["authorities"],
                    "sort": "largest",
                }
            ],
        },
        sources,
        results,
    )
    sblock = sql_bar["blocks"][0]
    assert sblock["provenance"] == "sql"
    assert [c["label"] for c in sblock["categories"]] == ["LONDON", "NORTH WEST", "NORTH EAST"]
    assert sblock["series"][0]["cells"] == [None, None, None]
    assert sblock["series"][0]["shown"] == ["33", "23", "12"]


def test_long_format_sql_line_chart() -> None:
    long_result = {
        "mode": "computed",
        "sql": "SELECT year, revenue, cost FROM a1 ORDER BY year",
        "filename": "Financials.xlsx",
        "worksheet": "P&L",
        "columns": [
            {
                "name": "year",
                "stored": None,
                "kind": "label",
                "header": "Year",
                "letter": None,
                "unit": "",
                "hidden": False,
            },
            {
                "name": "revenue",
                "stored": None,
                "kind": "value",
                "header": "Revenue",
                "letter": None,
                "unit": "USD M",
                "hidden": False,
            },
            {
                "name": "cost",
                "stored": None,
                "kind": "value",
                "header": "Cost",
                "letter": None,
                "unit": "USD M",
                "hidden": False,
            },
        ],
        "rows": [["2022", 120.0, 80.0], ["2023", 145.0, 90.0], ["2024", 170.0, 95.0]],
        "truncated": False,
        "limit": None,
        "row_meta": {},
    }
    src = {
        "document_id": "d-fin",
        "filename": "Financials.xlsx",
        "worksheet": "P&L",
        "page_start": 1,
        "page_end": 1,
        "result_key": "q-fin",
        "text": "Verified SQL.",
    }
    built = visual.materialize(
        {
            "title": "Revenue and cost (2022 to 2024)",
            "blocks": [
                {
                    "kind": "line",
                    "source": 1,
                    "period_column": "year",
                    "values": ["revenue", "cost"],
                }
            ],
        },
        [src],
        {"q-fin": long_result},
    )
    lblock = built["blocks"][0]
    assert lblock["periods"] == ["2022", "2023", "2024"]
    assert [line["name"] for line in lblock["lines"]] == ["Revenue", "Cost"]
    assert lblock["lines"][0]["delta_text"] == "+50"


def test_pdf_passage_numeric_verification_accepts_verbatim_and_refuses_invented() -> None:
    built = visual.materialize(
        {
            "title": "UMC Wafer Sales by Application (2017 to 2019)",
            "subtitle": "Share of wafer sales",
            "blocks": [
                {
                    "kind": "bar",
                    "source": 1,
                    "categories": ["Communication", "Consumer", "Computer", "Others"],
                    "series": [
                        {"name": "2017", "values": [46, 28, 15, 11]},
                        {"name": "2018", "values": [45, 29, 14, 12]},
                        {"name": "2019", "values": [53, 25, 13, 9]},
                    ],
                    "unit": "%",
                }
            ],
        },
        [UMC_PASSAGE],
        {},
    )
    block = built["blocks"][0]
    assert block["provenance"] == "passage" and block["source"]["page"] == 12
    assert block["series"][2]["shown"] == ["53", "25", "13", "9"]
    _sync_fixture("visual-passage.json", built)

    with pytest.raises(FigureRefused, match="not found verbatim"):
        visual.materialize(
            {
                "title": "Invented UMC",
                "blocks": [
                    {
                        "kind": "bar",
                        "source": 1,
                        "categories": ["Communication", "Consumer"],
                        "series": [{"name": "2019", "values": [53, 99]}],
                    }
                ],
            },
            [UMC_PASSAGE],
            {},
        )

    with pytest.raises(FigureRefused, match="spreadsheet"):
        visual.materialize(
            {
                "title": "Bypass spreadsheet",
                "blocks": [
                    {
                        "kind": "bar",
                        "source": 1,
                        "categories": ["Primary", "Secondary"],
                        "series": [{"name": "2018", "values": [4.0, 5.5]}],
                    }
                ],
            },
            [SCHOOL_SOURCE],
            {"q1": SCHOOL_RESULT},
        )


def test_multi_block_overview_requires_chart_and_caps_embedded_table() -> None:
    sources = [SCHOOL_SOURCE, COMPUTED_SOURCE]
    results = {"q1": SCHOOL_RESULT, "q2": COMPUTED_RESULT}

    with pytest.raises(FigureRefused, match="at least one bar or line chart"):
        visual.materialize(
            {
                "title": "All table dump",
                "blocks": [
                    {"kind": "table", "source": 1, "columns": ["school_type", "y2014", "y2018"]},
                    {"kind": "table", "source": 2, "columns": ["row_group", "authorities"]},
                ],
            },
            sources,
            results,
        )

    with pytest.raises(FigureRefused, match="at least two bars"):
        visual.materialize(
            {
                "title": "Single bar",
                "blocks": [
                    {
                        "kind": "bar",
                        "source": 1,
                        "category": "school_type",
                        "values": ["y2018"],
                        "rows": ["Special schools"],
                    }
                ],
            },
            sources,
            results,
        )

    with pytest.raises(FigureRefused, match="single value"):
        visual.materialize(
            {
                "title": "Single scalar",
                "blocks": [
                    {
                        "kind": "table",
                        "source": 1,
                        "columns": ["school_type", "y2018"],
                        "rows": ["Special schools"],
                    }
                ],
            },
            sources,
            results,
        )

    many_rows = {
        **COMPUTED_RESULT,
        "rows": [[f"Region {n}", n * 2] for n in range(1, 16)],
    }
    overview = visual.materialize(
        {
            "title": "Pupil Absence Overview (England 2018/19)",
            "subtitle": "Six half terms",
            "blocks": [
                {
                    "kind": "kpi_row",
                    "items": [
                        {
                            "label": "Overall absence",
                            "source": 1,
                            "value_column": "y2018",
                            "row_match": "Total",
                            "prior_column": "y2014",
                            "context": "All state-funded schools",
                        },
                        {
                            "label": "Special schools",
                            "source": 1,
                            "value_column": "y2018",
                            "row_match": "Special schools",
                            "prior_column": "y2014",
                        },
                        {
                            "label": "Primary schools",
                            "source": 1,
                            "value_column": "y2018",
                            "row_match": "State-funded primary",
                            "prior_column": "y2014",
                        },
                    ],
                },
                {
                    "kind": "line",
                    "source": 1,
                    "title": "Five-year absence trend",
                    "category": "school_type",
                    "values": ["y2014", "y2016", "y2018"],
                    "baseline": "Total",
                },
                {
                    "kind": "bar",
                    "source": 1,
                    "title": "2018/19 comparison by school type",
                    "category": "school_type",
                    "values": ["y2018"],
                    "sort": "largest",
                    "highlight": "Special schools",
                    "baseline": "Total",
                },
                {
                    "kind": "table",
                    "source": 2,
                    "title": "Authorities by region",
                    "columns": ["row_group", "authorities"],
                },
            ],
            "notes": [{"text": "Total row included as benchmark.", "source": 1}],
        },
        sources,
        {"q1": SCHOOL_RESULT, "q2": many_rows},
    )
    assert len(overview["blocks"]) == 4
    assert len(overview["blocks"][3]["rows"]) == visual.MAX_EMBEDDED_TABLE_ROWS
    assert "Shows 10 of 15 rows." in overview["caveats"]
    _sync_fixture("visual-overview.json", overview)


async def test_unified_agent_loop_runs_sql_self_corrects_visual_and_closes_duckdb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheets = {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}
    found = layout(sheets["Table 9"])
    columns = [
        Column(c.letter, c.name, c.header, "label" if c.letter == "C" else c.kind, c.unit)
        for c in derived(found)
    ]
    groups = {row for row, cells in found.rows.items() if "B" not in cells and row > 11}
    table = Table(found, "Table 9", "", columns, groups, {11}, groups)
    db_bytes = database([table])
    doc = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    table_card = card(0, table)
    pct = {c.letter: c.name for c in table.columns}["AE"]
    area = {c.letter: c.name for c in table.columns}["D"]
    closed = []
    original_close = sandbox.Workspace.close

    def tracked_close(self: sandbox.Workspace) -> None:
        closed.append(True)
        original_close(self)

    monkeypatch.setattr(sandbox.Workspace, "close", tracked_close)
    monkeypatch.setattr(table_agent.storage, "get_file", AsyncMock(return_value=db_bytes))
    monkeypatch.setattr(generation, "guidance", AsyncMock(return_value="Design"))

    sql = (
        f'SELECT _row, "{area}", "{pct}" FROM a1 '
        f"WHERE row_group = 'NORTH EAST (5)' AND row_kind = 'data' ORDER BY \"{pct}\" DESC LIMIT 3"
    )
    turns = iter(
        [
            AIMessageChunk(
                content="",
                tool_calls=[{"name": "RunSql", "args": {"sql": sql}, "id": "sql-1"}],
            ),
            # Deliberately name a bad column first to verify in-loop self-correction.
            AIMessageChunk(
                content="",
                tool_calls=[
                    {
                        "name": "BuildVisual",
                        "args": {
                            "title": "Top North East",
                            "blocks": [
                                {
                                    "kind": "bar",
                                    "source": 1,
                                    "category": "wrong_col",
                                    "values": [pct],
                                }
                            ],
                        },
                        "id": "vis-bad",
                    }
                ],
            ),
            AIMessageChunk(
                content="",
                tool_calls=[
                    {
                        "name": "BuildVisual",
                        "args": {
                            "title": "Top North East authorities",
                            "blocks": [
                                {
                                    "kind": "bar",
                                    "source": 1,
                                    "category": area,
                                    "values": [pct],
                                    "sort": "largest",
                                }
                            ],
                        },
                        "id": "vis-ok",
                    }
                ],
            ),
            AIMessageChunk(content="Middlesbrough leads the North East at 16.1% [1]."),
        ]
    )
    seen_tools: list[str] = []
    seen_messages: list = []

    class FakeModel:
        def bind_tools(self, tools: list, **_: object) -> Self:
            seen_tools.extend(t["name"] if isinstance(t, dict) else t.__name__ for t in tools)
            return self

        async def astream(self, messages: list) -> AsyncIterator[AIMessageChunk]:
            seen_messages.append(list(messages))
            yield next(turns)

    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: FakeModel())
    events: list[dict] = []
    state = {
        "question": "Chart top 3 North East authorities",
        "analysis": SimpleNamespace(
            intent="knowledge",
            question="Chart top 3 North East authorities",
            reasoning_effort="medium",
            language="en",
        ),
        "sources": [],
        "table_candidates": {"a1": (doc, table_card)},
        "available_tables": [table_agent.brief("a1", doc, table_card)],
        "ui_available": True,
    }
    result = await generation.respond(state, "Answer from evidence.", "medium", events.append)
    # Pure-spreadsheet runs bind DescribeTable, RunSql and BuildVisual without HTML diagram bloat.
    assert seen_tools == ["DescribeTable", "RunSql", "BuildVisual"]
    assert result["answer"] == "Middlesbrough leads the North East at 16.1% [1]."
    assert len(result["sources"]) == 1
    [act] = result["visualization"]["activities"]
    assert act["content"]["blocks"][0]["categories"][0]["label"] == "Middlesbrough"
    assert "Visual refused" in seen_messages[2][-1].content
    assert closed == [True]
