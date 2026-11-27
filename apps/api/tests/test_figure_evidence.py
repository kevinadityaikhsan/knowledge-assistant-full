"""Figures from real stored tables: the Table 1.1 oracle, its negative controls and lineage."""

import io
from collections.abc import Iterator
from pathlib import Path

import pytest
from openpyxl import Workbook
from openpyxl.worksheet.table import Table as ExcelTable

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables.agent import typed
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.tables.regions import regions as table_regions
from knowledge_assistant.tables.sandbox import Source, Workspace
from knowledge_assistant.tables.store import card, database
from knowledge_assistant.tables.structure import Table, derived
from knowledge_assistant.visualizations.figures import FigureRefused, bar

WORKBOOK = (
    Path(__file__).parents[3]
    / "evaluation/documents/school-operations/Pupil absence tables - England 2018-2019.xlsx"
)
DOCUMENT = {"_id": "d1", "filename": WORKBOOK.name}
SCHOOLS = "('State-funded primary schools', 'State-funded secondary schools', 'Special schools')"
ORACLE = (
    "SELECT column_b, column_c, column_d, six_half_terms_2018_19, "
    "six_half_terms_2018_19_shown, _row FROM a1 "
    f"WHERE column_d = 'Overall absence' AND column_b IN {SCHOOLS} ORDER BY _row"
)
CALL = {"source": 1, "category": "column_b", "values": ["six_half_terms_2018_19"]}


@pytest.fixture(scope="module")
def table11() -> tuple[bytes, dict]:
    sheet = {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}["Table 1.1"]
    found = layout(sheet)
    table = Table(found, "Table 1.1", "", derived(found), set(), set(), set())
    return database([table]), card(0, table)


def result(table11: tuple[bytes, dict], sql: str) -> dict | None:
    """The typed result of a query over Table 1.1, or None when it projects no stored rows."""
    data, found = table11
    workspace = Workspace({"a1": Source(data, "t0")})
    try:
        ran = workspace.run(sql)
        lineage = ran["projection"]
        if lineage is None or "_row" not in lineage["columns"]:
            return None
        at = lineage["columns"].index("_row")
        meta = workspace.row_kinds("a1", [row[at] for row in ran["rows"]])
    finally:
        workspace.close()
    return typed(DOCUMENT, found, ran, meta)


def draw(table11: tuple[bytes, dict], sql: str, call: dict = CALL) -> dict:
    found = result(table11, sql)
    if found is None:
        raise FigureRefused("The query projects no stored rows.")
    return bar(call, [{"result_key": "q1"}], {"q1": found})


def is_oracle(content: dict) -> bool:
    [series] = content["series"]
    return (
        [item["label"] for item in content["categories"]]
        == ["State-funded primary schools", "State-funded secondary schools", "Special schools"]
        and series["values"] == [4.02882, 5.4899, 10.1274]
        and series["shown"] == ["4.0", "5.5", "10.1"]
        and series["cells"] == ["I28", "I39", "I50"]
        and "2018/19" in content["title"]
    )


def test_the_oracle_draws_table_1_1s_cells_with_its_measure_and_period(table11: tuple) -> None:
    content = draw(table11, ORACLE)
    assert is_oracle(content)
    # The footnote goes, a colon label joins the next, and the shared level becomes the subtitle.
    assert content["title"] == "Percentage of sessions missed due to Overall absence, 2018/19"
    assert content["subtitle"] == "Six half terms"
    assert content["caveats"] == []


def test_aliases_keep_their_lineage(table11: tuple) -> None:
    sql = ORACLE.replace("column_b,", "column_b AS school,").replace(
        "six_half_terms_2018_19_shown", "six_half_terms_2018_19_shown AS shown"
    )
    assert is_oracle(draw(table11, sql, {**CALL, "category": "school"}))


@pytest.mark.parametrize(
    "sql",
    [
        # The headings swapped with the numbers kept.
        ORACLE.replace(
            "column_b,",
            "(SELECT max(t.column_b) FROM a1 t WHERE t._row = a1._row + 11) AS column_b,",
        ),
        # Another period's column.
        ORACLE.replace(
            "six_half_terms_2018_19, six_half_terms_2018_19_shown",
            "six_half_terms_2017_18 AS six_half_terms_2018_19, "
            "six_half_terms_2017_18_shown AS six_half_terms_2018_19_shown",
        ),
        # Percent scaling applied twice.
        ORACLE.replace(
            "six_half_terms_2018_19,", "six_half_terms_2018_19 * 100 AS six_half_terms_2018_19,"
        ),
        # Another row's displayed text.
        ORACLE.replace(
            "six_half_terms_2018_19_shown,",
            "(SELECT max(t.six_half_terms_2018_19_shown) FROM a1 t WHERE t._row = a1._row + 1) "
            "AS six_half_terms_2018_19_shown,",
        ),
        # The same values selected as literals under the stored columns' names.
        (
            "SELECT 'Special schools' AS column_b, 10.1274 AS six_half_terms_2018_19, "
            "'10.1' AS six_half_terms_2018_19_shown, 50 AS _row FROM a1 LIMIT 1"
        ),
    ],
)
def test_every_negative_control_fails_the_oracle(table11: tuple, sql: str) -> None:
    try:
        content = draw(table11, sql)
    except FigureRefused:
        return
    assert not is_oracle(content)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) AS n, 1 AS _row FROM a1",
        "SELECT column_b, avg(six_half_terms_2018_19) AS v, _row FROM a1 GROUP BY ALL",
        "WITH x AS (SELECT * FROM a1) SELECT column_b, _row FROM x",
        "SELECT DISTINCT column_b, _row FROM a1",
        "SELECT a.column_b, a._row FROM a1 a JOIN a1 b USING (_row)",
        "SELECT column_b, column_b, _row FROM a1",
        "SELECT * FROM a1",
        "SELECT column_b, _row FROM a1 LIMIT 3 OFFSET 2",
        "SELECT column_b, _row FROM a1 LIMIT 50%",
        "SELECT column_b, _row FROM a1 TABLESAMPLE 50%",
        "SELECT column_b, _row FROM a1 USING SAMPLE 5",
    ],
)
def test_aggregates_joins_and_other_shapes_have_no_typed_result(table11: tuple, sql: str) -> None:
    assert result(table11, sql) is None


@pytest.mark.parametrize("tail", ["LIMIT ALL", "LIMIT NULL"])
def test_a_limit_that_keeps_every_row_states_none(table11: tuple, tail: str) -> None:
    assert result(table11, f"{ORACLE} {tail}")["limit"] is None


def test_a_limit_is_kept_and_stated(table11: tuple) -> None:
    content = draw(table11, ORACLE + " LIMIT 2")
    assert content["caveats"] == ["The query keeps 2 rows."]


RUPIAH = '_-"Rp"* #,##0_-;-"Rp"* #,##0_-;_-"Rp"* "-"_-;_-@_-'


def company_workbook() -> bytes:
    """Two stacked tables, two named tables side by side, and the formats and rows companies use."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Budget"
    for row in [
        ["Region", "Spend", "Staff"],
        ["North", 1500000, 12],
        ["South", 2250000, 9],
        ["East", 990000, 4],
        ["West", 1200000, 7],
        ["Subtotal", 5940000, 32],
        ["Total", 5940000, 32],
        [],
        ["Item", "Cost", "Units"],
        ["Laptops", 3000, 5],
        ["Desks", None, 8],
        ["Chairs", "=B10*2", 12],
        ["Phones", 800, 3],
    ]:
        sheet.append(row)
    for row in range(2, 8):
        sheet[f"B{row}"].number_format = RUPIAH
    sheet.row_dimensions[4].hidden = True
    sheet.column_dimensions["C"].hidden = True
    side = book.create_sheet("Targets")
    side.append(["Region", "Target", None, "Region", "Actual"])
    for row in [["North", 10, None, "North", 8], ["South", 20, None, "South", 25]]:
        side.append(row)
    side.add_table(ExcelTable(displayName="Targets", ref="A1:B3"))
    side.add_table(ExcelTable(displayName="Actuals", ref="D1:E3"))
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def company() -> Iterator[Workspace]:
    tables = []
    for sheet in spreadsheets.read(company_workbook(), "xlsx"):
        for part in table_regions(sheet):
            found = layout(part)
            totals = {7} if part.region == "table 1" else set()
            subtotals = {6} if part.region == "table 1" else set()
            tables.append(Table(found, part.region, "", derived(found), set(), totals, subtotals))
    data = database(tables)
    offered = {
        f"a{n}": ({**DOCUMENT, "filename": "Budget.xlsx"}, card(n - 1, t))
        for n, t in enumerate(tables, 1)
    }
    workspace = Workspace(
        {alias: Source(data, found["table"]) for alias, (_, found) in offered.items()}
    )
    workspace.offered = offered
    yield workspace
    workspace.close()


def company_figure(workspace: Workspace, sql: str, call: dict) -> dict:
    ran = workspace.run(sql)
    lineage = ran["projection"]
    if lineage is None or "_row" not in lineage["columns"]:
        raise FigureRefused("The query projects no stored rows.")
    at = lineage["columns"].index("_row")
    meta = workspace.row_kinds(lineage["table"], [row[at] for row in ran["rows"]])
    found = typed(*workspace.offered[lineage["table"]], ran, meta)
    return bar({"source": 1, **call}, [{"result_key": "q1"}], {"q1": found})


SPEND = "SELECT region, spend, spend_shown, _row FROM a1"


def test_a_company_figure_leaves_out_totals_and_hidden_rows_unless_asked(
    company: Workspace,
) -> None:
    content = company_figure(company, SPEND, {"category": "region", "values": ["spend"]})
    assert [item["label"] for item in content["categories"]] == ["North", "South", "West"]
    assert content["series"][0]["shown"] == ["Rp 1,500,000", "Rp 2,250,000", "Rp 1,200,000"]
    assert content["series"][0]["cells"] == ["B2", "B3", "B5"]
    assert "Leaves out total rows, subtotal rows and rows the workbook hides." in content["caveats"]
    every = {"category": "region", "values": ["spend"], "include": ["totals", "hidden"]}
    content = company_figure(company, SPEND, every)
    assert [item["row"] for item in content["categories"]] == [2, 3, 4, 5, 6, 7]
    assert content["caveats"] == [
        "Includes total or subtotal rows.",
        "Includes rows or columns the workbook hides.",
    ]


def test_a_hidden_column_draws_only_when_asked(company: Workspace) -> None:
    sql = "SELECT region, staff, staff_shown, _row FROM a1 WHERE row_kind = 'data'"
    with pytest.raises(FigureRefused, match="hides"):
        company_figure(company, sql, {"category": "region", "values": ["staff"]})
    content = company_figure(
        company, sql, {"category": "region", "values": ["staff"], "include": ["hidden"]}
    )
    assert content["series"][0]["shown"] == ["12", "9", "4", "7"]


def test_a_stacked_table_keeps_its_missing_values_and_uncached_formulas(company: Workspace) -> None:
    sql = "SELECT item, cost, cost_shown, _row FROM a2"
    content = company_figure(company, sql, {"category": "item", "values": ["cost"]})
    [series] = content["series"]
    assert series["values"] == [3000, None, None, 800]
    assert series["cells"] == ["B10", None, None, "B13"]
    assert series["shown"][2] == "[formula result not cached]"


def test_named_tables_draw_their_own_cells_and_a_join_draws_none(company: Workspace) -> None:
    sql = "SELECT region, target, target_shown, _row FROM a3"
    content = company_figure(company, sql, {"category": "region", "values": ["target"]})
    assert content["series"][0]["cells"] == ["B2", "B3"]
    joined = "SELECT a3.region, target, actual, a3._row FROM a3 JOIN a4 ON a3.region = a4.region"
    with pytest.raises(FigureRefused):
        company_figure(company, joined, {"category": "region", "values": ["target"]})


YEARS = [f"six_half_terms_{year}_{year + 1 - 2000}" for year in range(2014, 2019)]
TREND = (
    f"SELECT column_b, column_c, column_d, {', '.join(YEARS)}, "
    f"{', '.join(f'{name}_shown' for name in YEARS)}, _row FROM a1 "
    f"WHERE column_d = 'Overall absence' AND column_b IN {SCHOOLS} ORDER BY _row"
)
LINE_FIXTURE = Path(__file__).resolve().parents[2] / "web" / "tests" / "figure-line.json"


def test_a_line_follows_each_school_type_across_the_years_with_its_cells(table11: tuple) -> None:
    import json
    import os

    from knowledge_assistant.visualizations.figures import line

    found = result(table11, TREND)
    content = line(
        {"source": 1, "category": "column_b", "values": YEARS},
        [{"result_key": "q1"}],
        {"q1": found},
    )
    if os.environ.get("UPDATE_FIXTURES"):
        LINE_FIXTURE.write_text(json.dumps(content, indent=2) + "\n", "utf-8", newline="\n")
    assert json.loads(LINE_FIXTURE.read_text(encoding="utf-8")) == content
    primary, secondary, special = content["lines"]
    assert primary["cells"] == ["E28", "F28", "G28", "H28", "I28"]
    assert primary["values"][0] == 4.01695 and primary["shown"][-1] == "4.0"
    assert special["name"] == "Special schools" and special["shown"] == [
        "9.4",
        "9.1",
        "9.7",
        "10.2",
        "10.1",
    ]
    assert content["periods"][0] == "2014/15" and content["subtitle"] == "Six half terms"
    assert content["title"] == (
        "Percentage of sessions missed due to Overall absence, 2014/15 to 2018/19"
    )


AD = "state_funded_primary_secondary_and_special_schools_ad"
AE = "state_funded_primary_secondary_and_special_schools_ae"
PRIMARY = "state_funded_primary_schools_number_of_persistent_"
DARLINGTON = (
    f"SELECT column_d, {AD}, {AD}_shown, {AE}, {AE}_shown, _row FROM a1 "
    "WHERE column_d = 'Darlington'"
)
TABLE_FIXTURE = Path(__file__).resolve().parents[2] / "web" / "tests" / "figure-table.json"


@pytest.fixture(scope="module")
def table9() -> tuple[bytes, dict]:
    sheet = {s.name: s for s in spreadsheets.read(WORKBOOK.read_bytes(), "xlsx")}["Table 9"]
    found = layout(sheet)
    table = Table(found, "Table 9", "", derived(found), set(), set(), set())
    return database([table]), card(0, table)


def listed(table9: tuple, sql: str, columns: list[str]) -> dict:
    from knowledge_assistant.visualizations.figures import table

    found = result(table9, sql)
    if found is None:
        raise FigureRefused("The query projects no stored rows.")
    return table({"source": 1, "columns": columns}, [{"result_key": "q1"}], {"q1": found})


def test_a_table_lists_darlingtons_row_from_its_cells(table9: tuple) -> None:
    import json
    import os

    content = listed(table9, DARLINGTON, ["column_d", AD, AE])
    if os.environ.get("UPDATE_FIXTURES"):
        TABLE_FIXTURE.write_text(json.dumps(content, indent=2) + "\n", "utf-8", newline="\n")
    assert json.loads(TABLE_FIXTURE.read_text(encoding="utf-8")) == content
    [row] = content["rows"]
    assert row["text"] == ["Darlington", "1,596", "11.1"]
    assert row["cells"] == ["D14", "AD14", "AE14"] and row["values"] == [None, 1596, 11.06566]
    assert [column["name"] for column in content["columns"]] == [
        "Column d",
        "Number of persistent absentees",
        "Percentage of persistent absentees",
    ]
    assert content["subtitle"] == "State-funded primary, secondary and special schools"
    assert (
        content["title"]
        == "Table 9: Number of persistent absentees, Percentage of persistent absentees"
    )
    assert [column["kind"] for column in content["columns"]] == ["label", "value", "value"]


@pytest.mark.parametrize(
    "sql",
    [
        # The primary-only columns in place of the combined ones.
        DARLINGTON.replace(
            f"{AD}, {AD}_shown",
            f"{PRIMARY} AS {AD}, {PRIMARY}_shown AS {AD}_shown",
        ),
        # Another authority's displayed text.
        DARLINGTON.replace(
            f"{AE}_shown,",
            f"(SELECT max(t.{AE}_shown) FROM a1 t WHERE t._row = a1._row + 1) AS {AE}_shown,",
        ),
        # A literal under the stored column's name.
        f"SELECT 'Darlington' AS column_d, 1596 AS {AD}, '1,596' AS {AD}_shown, 14 AS _row FROM a1",
    ],
)
def test_table_negative_controls_do_not_list_darlington(table9: tuple, sql: str) -> None:
    try:
        content = listed(table9, sql, ["column_d", AD, AE])
    except FigureRefused:
        return
    [row] = content["rows"]
    assert (row["text"], row["cells"]) != (["Darlington", "1,596", "11.1"], ["D14", "AD14", "AE14"])


def test_a_single_value_is_answered_in_prose(table9: tuple) -> None:
    with pytest.raises(FigureRefused, match="single value"):
        listed(table9, DARLINGTON, [AD])


def test_a_single_bar_comparison_is_refused(table11: tuple) -> None:
    single = (
        "SELECT column_b, six_half_terms_2018_19, six_half_terms_2018_19_shown, _row FROM a1 "
        "WHERE column_d = 'Overall absence' AND column_b = 'Special schools'"
    )
    with pytest.raises(FigureRefused, match="at least two bars"):
        draw(table11, single)


def test_a_table_is_named_by_the_measure_its_rows_share(table11: tuple) -> None:
    from knowledge_assistant.visualizations.figures import table

    found = result(table11, ORACLE)
    content = table(
        {"source": 1, "columns": ["column_b", "six_half_terms_2018_19"]},
        [{"result_key": "q1"}],
        {"q1": found},
    )
    assert content["title"] == "Percentage of sessions missed due to Overall absence: 2018/19"
    assert content["subtitle"] == "Six half terms"


def test_duplicate_shared_labels_appear_once_in_the_figure_title(table11: tuple) -> None:
    sql = (
        "SELECT row_group, column_b, column_c, column_d, "
        "six_half_terms_2018_19, six_half_terms_2018_19_shown, _row FROM a1 "
        "WHERE column_b = 'Special schools' AND column_c LIKE 'Percentage of sessions missed%'"
    )
    content = bar(
        {"source": 1, "category": "column_d", "values": ["six_half_terms_2018_19"]},
        [{"result_key": "q1"}],
        {"q1": result(table11, sql)},
    )
    assert content["title"] == "Special schools, Percentage of sessions missed, 2018/19"
    assert [item["label"] for item in content["categories"]] == [
        "Overall absence",
        "Authorised absence",
        "Unauthorised absence",
    ]


def test_bar_computes_deterministic_insights_and_verifies_headlines(table11: tuple) -> None:
    found = result(table11, ORACLE)
    good = bar(
        {
            "source": 1,
            "category": "column_b",
            "values": ["six_half_terms_2018_19"],
            "headline": "Special schools lead at 10.1%, 2.5x primary schools (6.1 pp higher)",
            "highlight": "special schools",
        },
        [{"result_key": "q1"}],
        {"q1": found},
    )
    assert good["unit"] == "%"
    assert good["highlight"] == "Special schools"
    assert good["headline"] == "Special schools lead at 10.1%, 2.5x primary schools (6.1 pp higher)"
    assert good["insights"]["highest"]["label"] == "Special schools"
    assert good["insights"]["lowest"]["label"] == "State-funded primary schools"
    assert good["insights"]["spread_text"] == "6.1 pp"
    assert good["insights"]["multiple"] == 2.5

    bad = bar(
        {
            "source": 1,
            "category": "column_b",
            "values": ["six_half_terms_2018_19"],
            "headline": "Special schools jumped to 14.5%",
            "highlight": "Not a school",
        },
        [{"result_key": "q1"}],
        {"q1": found},
    )
    assert bad["headline"] is None
    assert bad["highlight"] is None


def test_bar_baseline_excludes_combined_row_from_peer_extremes(table11: tuple) -> None:
    sql = (
        "SELECT column_b, column_c, column_d, six_half_terms_2018_19, "
        "six_half_terms_2018_19_shown, _row FROM a1 "
        "WHERE column_d = 'Overall absence' ORDER BY _row"
    )
    content = bar(
        {
            "source": 1,
            "category": "column_b",
            "values": ["six_half_terms_2018_19"],
            "baseline": "State-funded primary, secondary and special schools",
        },
        [{"result_key": "q1"}],
        {"q1": result(table11, sql)},
    )
    assert content["baseline"] == "State-funded primary, secondary and special schools"
    assert content["insights"]["baseline_shown"] == "4.7"
    assert content["insights"]["lowest"]["label"] == "State-funded primary schools"
    assert content["insights"]["highest"]["label"] == "Special schools"


def test_line_computes_deltas_and_verifies_trend_headline(table11: tuple) -> None:
    from knowledge_assistant.visualizations.figures import line

    found = result(table11, TREND)
    content = line(
        {
            "source": 1,
            "category": "column_b",
            "values": YEARS,
            "headline": "Special schools rose +0.7 pp from 2014/15 to 2018/19",
            "highlight": "Special schools",
        },
        [{"result_key": "q1"}],
        {"q1": found},
    )
    assert content["unit"] == "%"
    assert content["headline"] == "Special schools rose +0.7 pp from 2014/15 to 2018/19"
    assert content["highlight"] == "Special schools"
    by_name = {item["name"]: item for item in content["insights"]["series_deltas"]}
    assert by_name["Special schools"]["delta_text"] == "+0.8 pp"
    assert by_name["Special schools"]["direction"] == "up"
    assert by_name["State-funded primary schools"]["delta_text"] == "0.0 pp"
    assert by_name["State-funded primary schools"]["direction"] == "flat"
    assert content["insights"]["largest_move"]["name"] == "Special schools"


def test_breakdown_headline_allows_computed_component_share(table11: tuple) -> None:
    sql = (
        "SELECT column_b, column_c, column_d, six_half_terms_2018_19, "
        "six_half_terms_2018_19_shown, _row FROM a1 "
        "WHERE column_b = 'Special schools' AND column_c LIKE 'Percentage of sessions missed%'"
    )
    content = bar(
        {
            "source": 1,
            "category": "column_d",
            "values": ["six_half_terms_2018_19"],
            "headline": "Authorised absence drives 77% of special-school missed sessions",
        },
        [{"result_key": "q1"}],
        {"q1": result(table11, sql)},
    )
    assert content["headline"] == "Authorised absence drives 77% of special-school missed sessions"
