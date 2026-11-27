"""Server-bound composable dashboards materialized from real workbook tables."""

import json
import os
from pathlib import Path

import pytest

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import agent, sandbox
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.tables.store import card, database
from knowledge_assistant.tables.structure import Table, derived
from knowledge_assistant.visualizations import dashboard, figures

WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)
DASHBOARD_FIXTURE = Path(__file__).resolve().parents[2] / "web" / "tests" / "figure-dashboard.json"
YEARS = [f"six_half_terms_{year}_{year + 1 - 2000}" for year in range(2014, 2019)]
SCHOOLS = "('State-funded primary schools', 'State-funded secondary schools', 'Special schools')"


@pytest.fixture(scope="module")
def table11() -> tuple[bytes, dict]:
    sheet = {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}["Table 1.1"]
    found = layout(sheet)
    table = Table(found, "Table 1.1", "", derived(found), set(), set(), set())
    return database([table]), card(0, table)


def query_result(table_data: tuple[bytes, dict], sql: str) -> dict:
    db_bytes, table_card = table_data
    workspace = sandbox.Workspace({"a1": sandbox.Source(db_bytes, table_card["table"])})
    try:
        ran = workspace.run(sql)
        at = ran["projection"]["columns"].index("_row")
        rows = [row[at] for row in ran["rows"] if isinstance(row[at], int)]
        meta = workspace.row_kinds("a1", rows)
    finally:
        workspace.close()
    document = {"filename": WORKBOOK.name}
    return agent.typed(document, table_card, ran, meta)


def test_dashboard_binds_kpis_tabs_charts_and_tables_from_workbook(
    table11: tuple[bytes, dict],
) -> None:
    sql_all = (
        f"SELECT column_b, column_c, column_d, {', '.join(YEARS)}, "
        f"{', '.join(f'{col}_shown' for col in YEARS)}, _row FROM a1 "
        "WHERE column_d = 'Overall absence' ORDER BY _row"
    )
    sql_schools = (
        f"SELECT column_b, column_c, column_d, {', '.join(YEARS)}, "
        f"{', '.join(f'{col}_shown' for col in YEARS)}, _row FROM a1 "
        f"WHERE column_d = 'Overall absence' AND column_b IN {SCHOOLS} ORDER BY _row"
    )
    sql_special = (
        "SELECT column_b, column_c, column_d, six_half_terms_2018_19, "
        "six_half_terms_2018_19_shown, _row FROM a1 "
        "WHERE column_b = 'Special schools' AND column_c LIKE 'Percentage of sessions missed%'"
    )
    results = {
        "q1": query_result(table11, sql_all),
        "q2": query_result(table11, sql_schools),
        "q3": query_result(table11, sql_special),
    }
    sources = [
        {"filename": WORKBOOK.name, "worksheet": "Table 1.1", "result_key": "q1"},
        {"filename": WORKBOOK.name, "worksheet": "Table 1.1", "result_key": "q2"},
        {"filename": WORKBOOK.name, "worksheet": "Table 1.1", "result_key": "q3"},
    ]
    call = {
        "title": "Pupil absence dashboard",
        "headline": (
            "Special schools report the highest overall absence at 10.1% versus 4.7% overall"
        ),
        "subtitle": "England · State-funded schools · 2014/15 to 2018/19",
        "kpis": [
            {
                "source": 1,
                "label": "All schools overall absence",
                "value_column": "six_half_terms_2018_19",
                "row_column": "column_b",
                "row_match": "State-funded primary, secondary and special schools",
                "prior_column": "six_half_terms_2017_18",
                "context": "of possible sessions",
            },
            {
                "source": 2,
                "label": "Primary schools",
                "value_column": "six_half_terms_2018_19",
                "row_column": "column_b",
                "row_match": "State-funded primary schools",
                "prior_column": "six_half_terms_2017_18",
                "context": "of possible sessions",
            },
            {
                "source": 2,
                "label": "Secondary schools",
                "value_column": "six_half_terms_2018_19",
                "row_column": "column_b",
                "row_match": "State-funded secondary schools",
                "prior_column": "six_half_terms_2017_18",
                "context": "of possible sessions",
            },
            {
                "source": 2,
                "label": "Special schools",
                "value_column": "six_half_terms_2018_19",
                "row_column": "column_b",
                "row_match": "Special schools",
                "prior_column": "six_half_terms_2017_18",
                "context": "of possible sessions",
            },
        ],
        "tabs": [
            {
                "label": "Overview",
                "panels": [
                    {
                        "kind": "bar",
                        "span": "half",
                        "source": 1,
                        "category": "column_b",
                        "values": ["six_half_terms_2018_19"],
                        "order": "six_half_terms_2018_19",
                        "highlight": "Special schools",
                        "baseline": "State-funded primary, secondary and special schools",
                        "headline": "Special schools lead at 10.1%, more than 2.5x primary schools",
                    },
                    {
                        "kind": "line",
                        "span": "half",
                        "source": 2,
                        "category": "column_b",
                        "values": YEARS,
                        "highlight": "Special schools",
                        "headline": "Special schools rose +0.8 pp from 2014/15 to 2018/19",
                    },
                ],
            },
            {
                "label": "Special schools breakdown",
                "panels": [
                    {
                        "kind": "bar",
                        "span": "half",
                        "source": 3,
                        "category": "column_d",
                        "values": ["six_half_terms_2018_19"],
                        "order": "six_half_terms_2018_19",
                        "headline": (
                            "Authorised absence drives 77% of special-school missed sessions"
                        ),
                    },
                    {
                        "kind": "table",
                        "span": "half",
                        "source": 2,
                        "columns": ["column_b", "six_half_terms_2017_18", "six_half_terms_2018_19"],
                    },
                ],
            },
        ],
        "notes": [
            {
                "text": (
                    "Absence rates measure missed sessions as a percentage of possible sessions."
                ),
                "source": 1,
            }
        ],
    }
    content = dashboard.materialize(call, sources, results)
    if os.environ.get("UPDATE_FIXTURES") or not DASHBOARD_FIXTURE.exists():
        DASHBOARD_FIXTURE.write_text(json.dumps(content, indent=2) + "\n", "utf-8", newline="\n")
    assert json.loads(DASHBOARD_FIXTURE.read_text(encoding="utf-8")) == content
    assert content["kind"] == "dashboard"
    assert content["headline"] == call["headline"]
    assert len(content["kpis"]) == 4
    assert content["kpis"][0]["shown"] == "4.7" and content["kpis"][0]["delta_text"] == "-0.1 pp"
    assert content["kpis"][3]["shown"] == "10.1" and content["kpis"][3]["cell"] == "I50"
    assert [tab["label"] for tab in content["tabs"]] == ["Overview", "Special schools breakdown"]
    assert figures.cited(content) == [1, 2, 3]
    assert content["caveats"] == []


def test_dashboard_omits_bad_panel_with_caveat_and_refuses_when_all_fail(
    table11: tuple[bytes, dict],
) -> None:
    sql_schools = (
        "SELECT column_b, column_c, column_d, six_half_terms_2018_19, "
        "six_half_terms_2018_19_shown, _row FROM a1 "
        f"WHERE column_d = 'Overall absence' AND column_b IN {SCHOOLS} ORDER BY _row"
    )
    results = {"q1": query_result(table11, sql_schools)}
    sources = [{"filename": WORKBOOK.name, "worksheet": "Table 1.1", "result_key": "q1"}]
    partial = dashboard.materialize(
        {
            "title": "Partial dashboard",
            "headline": "Hallucinated 99.9% rate",
            "tabs": [
                {
                    "label": "Overview",
                    "panels": [
                        {
                            "kind": "bar",
                            "source": 1,
                            "category": "column_b",
                            "values": ["six_half_terms_2018_19"],
                        },
                        {
                            "kind": "bar",
                            "source": 9,
                            "category": "column_b",
                            "values": ["six_half_terms_2018_19"],
                        },
                    ],
                }
            ],
        },
        sources,
        results,
    )
    assert partial["headline"] is None
    assert len(partial["tabs"][0]["panels"]) == 1
    assert any("Omitted panel" in item for item in partial["caveats"])

    with pytest.raises(figures.FigureRefused, match="None of the dashboard panels"):
        dashboard.materialize(
            {
                "title": "Empty dashboard",
                "tabs": [
                    {
                        "label": "Overview",
                        "panels": [
                            {
                                "kind": "bar",
                                "source": 9,
                                "category": "column_b",
                                "values": ["six_half_terms_2018_19"],
                            }
                        ],
                    }
                ],
            },
            sources,
            results,
        )
