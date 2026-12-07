"""A visual answer's surface draws only checked components and the answer's own query data."""

import json
from pathlib import Path

import pytest

from knowledge_assistant.visualizations import surfaces
from knowledge_assistant.visualizations.surfaces import SurfaceRefused

CATALOG = json.loads(
    (Path(__file__).resolve().parents[2] / "web" / "tests" / "visual-catalog.json").read_text(
        "utf-8"
    )
)


def found(key: str, labels: list[str], values: list[float], places: int = 1) -> dict:
    """A typed query result as the table session returns it."""
    return {
        "key": key,
        "columns": [
            {"name": "school_type", "role": "label", "label": "School type", "places": None},
            {"name": "rate", "role": "value", "label": "Rate", "type": "percent", "places": places},
        ],
        "rows": [[label, value] for label, value in zip(labels, values, strict=True)],
        "truncated": False,
    }


ABSENCE = surfaces.prepared(
    found("q1", ["Special", "Secondary", "Primary"], [10.1274, 5.4899, 4.02882])
)


def chart(**props: object) -> list[dict]:
    node = {"id": "root", "component": "Chart", "data": {"@path": "/q1"}, "xKey": "school_type"}
    node |= {"series": ["rate"], **props}
    create = {"surfaceId": "absence", "components": [node]}
    return [{"version": "1.0", "createSurface": create}]


def check(operations: list[dict], queries: dict | None = None, texts: list[str] = ()) -> list:
    queries = queries or {"q1": ABSENCE}
    return surfaces.checked(
        operations, CATALOG, queries, surfaces.allowed_numbers(queries, list(texts))
    )


def test_a_query_becomes_chart_data_at_its_decimals_and_table_text_grouped() -> None:
    counts = surfaces.prepared(found("q2", ["All"], [6642757.0], places=0))
    assert ABSENCE["rows"] == [
        {"school_type": "Special", "rate": "10.1"},
        {"school_type": "Secondary", "rate": "5.5"},
        {"school_type": "Primary", "rate": "4.0"},
    ]
    assert counts["rows"][0]["rate"] == "6642757" and counts["table"][0]["rate"] == "6,642,757"
    assert ABSENCE["profile"]["rate"] == {
        "smallest": 4.0,
        "largest": 10.1,
        "spread": 0.604,
        "kind": "percent",
        "unit": "",
    }


def test_a_bar_chart_from_zero_is_filled_with_the_querys_rows() -> None:
    operations = check(chart(chartType="bar", yAxis={"min": 0}))
    model = operations[0]["createSurface"]["dataModel"]
    assert model == {"q1": ABSENCE["rows"], "q1_table": ABSENCE["table"]}
    activity = surfaces.activity(operations, "copilotkit/standard@1")
    assert activity["id"] == "genui:absence" and activity["activityType"] == "generative-ui-surface"
    assert activity["content"]["status"] == "ready" and activity["content"]["target"] == "chat"


@pytest.mark.parametrize(
    ("props", "reason"),
    [
        ({"chartType": "bar"}, "set yAxis.min to 0"),
        ({"chartType": "bar", "yAxis": {"min": 4}}, "set yAxis.min to 0"),
        ({"chartType": "pie", "series": ["nope"]}, "has no column nope"),
        ({"chartType": "bubble"}, "chartType"),
        ({"data": [{"school_type": "Special", "rate": 12}]}, "Bind a Chart's data"),
        ({"colour": "red"}, "Chart has no prop colour"),
    ],
)
def test_a_chart_that_misleads_or_breaks_the_catalog_is_refused(props: dict, reason: str) -> None:
    with pytest.raises(SurfaceRefused, match=reason):
        check(chart(**props))


def test_values_too_close_for_bars_from_zero_must_take_another_form() -> None:
    close = {"q1": surfaces.prepared(found("q1", ["A", "B", "C"], [98.1, 98.3, 98.4]))}
    with pytest.raises(SurfaceRefused, match="would look alike"):
        check(chart(chartType="bar", yAxis={"min": 0}), close)
    # A line or dots may fit their axis to the values.
    assert check(chart(chartType="scatter", yAxis={"min": 98}), close)
    # Equal values are drawn as the equal bars they are.
    equal = {"q1": surfaces.prepared(found("q1", ["A", "B"], [98.1, 98.1]))}
    assert check(chart(chartType="bar", yAxis={"min": 0}), equal)


def test_a_number_the_evidence_lacks_is_refused_and_one_it_holds_is_kept() -> None:
    def titled(text: str) -> list[dict]:
        operations = chart(chartType="bar", yAxis={"min": 0})
        operations[0]["createSurface"]["components"][0]["id"] = "chart"
        title = {"id": "title", "component": "Title", "text": text}
        root = {"id": "root", "component": "Column", "children": ["title", "chart"]}
        operations[0]["createSurface"]["components"] += [title, root]
        return operations

    assert check(titled("Special schools miss 10.1% of sessions"))
    with pytest.raises(SurfaceRefused, match="lack: 12.5"):
        check(titled("Special schools miss 12.5% of sessions"))
    assert check(titled("Rates in 2018/19"), texts=["Absence in 2018/19"])
    # A column's label and period are the query's own words.
    periods = found("q1", ["A"], [4.0])
    periods["columns"][1] |= {"label": "Rate 2017/18", "period": "2018/19"}
    queries = {"q1": surfaces.prepared(periods)}
    assert check(titled("Rates in 2017/18 and 2018/19"), queries)


def test_a_calculator_starts_its_inputs_anywhere_and_takes_its_formula_from_a_source() -> None:
    slider = {
        "id": "sessions",
        "component": "Slider",
        "label": "Sessions missed",
        "value": {"@path": "/missed"},
        "min": 0,
        "max": 380,
    }
    expression = "missed / possible * 100"
    result = {
        "id": "root",
        "component": "Column",
        "children": ["sessions", "rate"],
    }
    rate = {
        "id": "rate",
        "component": "Text",
        "text": {
            "@call": "calc",
            "args": {"expression": expression, "missed": {"@path": "/missed"}, "possible": 380},
        },
    }
    create = {
        "surfaceId": "calculator",
        "dataModel": {"missed": 25},
        "components": [result, slider, rate],
    }
    operations = [{"version": "1.0", "createSurface": create}]
    source = "Overall absence rate = total absence sessions / total possible sessions x 100"
    with pytest.raises(SurfaceRefused, match="lack: 380"):
        check(operations, texts=[source])
    assert check(operations, texts=[source, "A school year has 380 possible sessions."])


def test_a_surface_that_names_missing_parts_or_data_is_refused() -> None:
    operations = chart(chartType="line")
    operations[0]["createSurface"]["components"][0] |= {"id": "chart"}
    with pytest.raises(SurfaceRefused, match='id "root"'):
        check(operations)
    column = [{"id": "root", "component": "Column", "children": ["gone"]}]
    with pytest.raises(SurfaceRefused, match="missing component gone"):
        check([{"version": "1.0", "createSurface": {"surfaceId": "s", "components": column}}])
    table = [{"id": "root", "component": "Table", "rows": {"@path": "/q9_table"}}]
    with pytest.raises(SurfaceRefused, match="neither a query nor set"):
        check([{"version": "1.0", "createSurface": {"surfaceId": "s", "components": table}}])


def test_values_by_period_are_turned_to_one_row_per_period_for_a_line() -> None:
    result = {
        "key": "q3",
        "columns": [
            {"name": "school", "role": "label", "label": "School", "places": None},
            {"name": "measure", "role": "label", "label": "Measure", "places": None},
            {"name": "v17", "role": "value", "label": "Rate", "period": "2017/18", "places": 1},
            {"name": "v18", "role": "value", "label": "Rate", "period": "2018/19", "places": 1},
        ],
        "rows": [["Primary", "Overall", 4.21, 4.02], ["Special", "Overall", 10.2, 10.1]],
        "truncated": False,
    }
    queries = surfaces.with_turns({"q3": surfaces.prepared(result)})
    turned = queries["q3_periods"]
    # The measure repeats on every row, so the schools alone name the series.
    assert turned["rows"] == [
        {"period": "2017/18", "Primary": "4.2", "Special": "10.2"},
        {"period": "2018/19", "Primary": "4.0", "Special": "10.1"},
    ]
    line = chart(chartType="line", data={"@path": "/q3_periods"}, xKey="period")
    line[0]["createSurface"]["components"][0]["series"] = ["Primary", "Special"]
    assert check(line, queries)[0]["createSurface"]["dataModel"]["q3_periods"] == turned["rows"]
    # One period, or two columns of the same period, are not a series over time.
    result["columns"][3]["period"] = "2017/18"
    assert surfaces.by_period(surfaces.prepared(result)) is None


def test_a_table_repeats_a_row_over_the_columns_it_chooses_and_is_filled() -> None:
    components = [
        {"id": "root", "component": "Table", "columns": ["School type", "Rate"]},
        {"id": "row", "component": "TableRow", "children": ["name", "rate"]},
        {"id": "name", "component": "TableCell", "text": {"@path": "school_type"}},
        {"id": "rate", "component": "TableCell", "text": {"@path": "rate"}},
    ]
    components[0]["children"] = {"componentId": "row", "path": "/q1_table"}
    create = {"surfaceId": "rates", "components": components}
    model = check([{"version": "1.0", "createSurface": create}])[0]["createSurface"]["dataModel"]
    assert model["q1_table"][0] == {"school_type": "Special", "rate": "10.1"}


def absence_types() -> dict:
    """Rates by school and absence type, one row each, as a sheet stores them."""
    types = ["Overall", "Authorised", "Unauthorised"]
    values = {"Primary": [4.0, 2.9, 1.1], "Special": [10.1, 7.8, 2.3]}
    return {
        "key": "q4",
        "columns": [
            {"name": "school", "role": "label", "label": "School", "places": None},
            {"name": "measure", "role": "label", "label": "Measure", "places": None},
            {"name": "kind", "role": "label", "label": "Absence type", "places": None},
            {"name": "rate", "role": "value", "label": "Rate", "type": "percent", "places": 1},
        ],
        "rows": [
            [school, "Sessions missed", kind, value]
            for school, rates in values.items()
            for kind, value in zip(types, rates, strict=True)
        ],
        "truncated": False,
    }


def test_one_value_by_two_labels_is_turned_to_a_column_per_second_label() -> None:
    queries = surfaces.with_turns({"q4": surfaces.prepared(absence_types())})
    turned = queries["q4_by_kind"]
    assert [c["name"] for c in turned["columns"]] == [
        "school",
        "Overall",
        "Authorised",
        "Unauthorised",
    ]
    assert turned["rows"][1] == {
        "school": "Special",
        "Overall": "10.1",
        "Authorised": "7.8",
        "Unauthorised": "2.3",
    }
    assert "q4_periods" not in queries


def test_stacked_bars_take_the_parts_and_never_their_total() -> None:
    queries = surfaces.with_turns({"q4": surfaces.prepared(absence_types())})

    def stacked(series: list[str]) -> list[dict]:
        operations = chart(chartType="bar", yAxis={"min": 0}, stacked=True, xKey="school")
        operations[0]["createSurface"]["components"][0] |= {
            "data": {"@path": "/q4_by_kind"},
            "series": series,
        }
        return operations

    assert check(stacked(["Authorised", "Unauthorised"]), queries)
    with pytest.raises(SurfaceRefused, match="Overall is the sum of the other series"):
        check(stacked(["Overall", "Authorised", "Unauthorised"]), queries)


def table_one_one(units: list[str]) -> dict:
    """Table 1.1's mixed column: counts and rates in one value column, each row with its unit."""
    rows = {
        "count": [12, "Number of schools", 21214.0, "21,214"],
        "percent": [17, "Overall absence", 4.7, "4.7"],
    }
    return {
        "key": "q5",
        "columns": [
            {"name": "_row", "role": "row", "label": "_row", "places": None},
            {"name": "measure", "role": "label", "label": "Measure", "places": None},
            {"name": "value", "role": "value", "label": "2018/19", "type": "mixed", "places": 1},
            {"name": "value_shown", "role": "shown", "label": "2018/19", "places": None},
        ],
        "rows": [rows[unit] for unit in units],
        "row_meta": {str(rows[unit][0]): {"kind": "data", "unit": unit} for unit in units},
        "truncated": False,
    }


def test_a_mixed_column_is_drawn_at_each_cells_decimals_and_one_unit_per_chart() -> None:
    mixed = {"q5": surfaces.prepared(table_one_one(["count", "percent"]))}
    assert [row["value"] for row in mixed["q5"]["rows"]] == ["21214", "4.7"]
    assert mixed["q5"]["profile"]["value"]["units"] == ["count", "percent"]
    bars = chart(chartType="bar", yAxis={"min": 0}, data={"@path": "/q5"}, xKey="measure")
    bars[0]["createSurface"]["components"][0]["series"] = ["value"]
    with pytest.raises(SurfaceRefused, match="holds count and percent rows"):
        check(bars, mixed)
    rates = {"q5": surfaces.prepared(table_one_one(["percent"]))}
    assert check(bars, rates)
