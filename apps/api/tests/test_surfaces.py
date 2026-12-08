"""A visual answer's surface draws only checked components and the answer's own query data."""

import json
from pathlib import Path

import pytest

from knowledge_assistant.visualizations import datasets, surfaces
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


ABSENCE = datasets.prepared(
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
    counts = datasets.prepared(found("q2", ["All"], [6642757.0], places=0))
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
    # Charts read numbers, as a pie sums them and a scatter places them on a scale.
    assert model == {"q1": datasets.chart_rows(ABSENCE), "q1_table": ABSENCE["table"]}
    # Each number keeps its source text beside it, so a chart writes 4.0 where the source does.
    assert model["q1"][0] == {"school_type": "Special", "rate": 10.1, "rate_shown": "10.1"}
    assert model["q1"][2] == {"school_type": "Primary", "rate": 4.0, "rate_shown": "4.0"}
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
    close = {"q1": datasets.prepared(found("q1", ["A", "B", "C"], [98.1, 98.3, 98.4]))}
    with pytest.raises(SurfaceRefused, match="would look alike"):
        check(chart(chartType="bar", yAxis={"min": 0}), close)
    # A line or dots may fit their axis to the values.
    assert check(chart(chartType="scatter", yAxis={"min": 98}), close)
    # Equal values are drawn as the equal bars they are.
    equal = {"q1": datasets.prepared(found("q1", ["A", "B"], [98.1, 98.1]))}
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
    queries = {"q1": datasets.prepared(periods)}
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
    queries = datasets.with_turns({"q3": datasets.prepared(result)})
    turned = queries["q3_periods"]
    # The measure repeats on every row, so the schools alone name the series.
    assert turned["rows"] == [
        {"period": "2017/18", "Primary": "4.2", "Special": "10.2"},
        {"period": "2018/19", "Primary": "4.0", "Special": "10.1"},
    ]
    line = chart(chartType="line", data={"@path": "/q3_periods"}, xKey="period")
    line[0]["createSurface"]["components"][0]["series"] = ["Primary", "Special"]
    assert check(line, queries)[0]["createSurface"]["dataModel"][
        "q3_periods"
    ] == datasets.chart_rows(turned)
    # One period, or two columns of the same period, are not a series over time.
    result["columns"][3]["period"] = "2017/18"
    assert datasets.by_period(datasets.prepared(result)) is None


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
    queries = datasets.with_turns({"q4": datasets.prepared(absence_types())})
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
    queries = datasets.with_turns({"q4": datasets.prepared(absence_types())})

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
    mixed = {"q5": datasets.prepared(table_one_one(["count", "percent"]))}
    assert [row["value"] for row in mixed["q5"]["rows"]] == ["21214", "4.7"]
    assert mixed["q5"]["profile"]["value"]["units"] == ["count", "percent"]
    bars = chart(chartType="bar", yAxis={"min": 0}, data={"@path": "/q5"}, xKey="measure")
    bars[0]["createSurface"]["components"][0]["series"] = ["value"]
    with pytest.raises(SurfaceRefused, match="holds count and percent rows"):
        check(bars, mixed)
    rates = {"q5": datasets.prepared(table_one_one(["percent"]))}
    assert check(bars, rates)


def test_a_drawing_keeps_every_shape_and_label_inside_its_view() -> None:
    def drawing(**shapes: object) -> list[dict]:
        node = {"id": "root", "component": "Svg", "viewBox": "0 0 340 120", **shapes}
        return [{"version": "1.0", "createSurface": {"surfaceId": "flow", "components": [node]}}]

    box = {"x": 60, "y": 10, "width": 220, "height": 44, "rx": 8, "fill": "none"}
    label = {
        "x": 170,
        "y": 37,
        "text": "Death or specified injury?",
        "size": 13,
        "anchor": "middle",
    }
    assert check(drawing(rects=[box], texts=[label]))
    wide = {**box, "x": 290, "width": 60}
    with pytest.raises(SurfaceRefused, match="Keep the rect at 290,10 inside the viewBox"):
        check(drawing(rects=[wide]))
    long = {**label, "x": 300, "anchor": "start"}
    with pytest.raises(SurfaceRefused, match=r"Keep the text 'Death or specified injury\?' inside"):
        check(drawing(texts=[long]))


def test_a_number_a_source_spells_out_may_be_written_as_digits() -> None:
    label = {"id": "root", "component": "Text", "text": "Over 7 days off work?"}
    operations = [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": [label]}}]
    assert check(operations, texts=["away from work for more than seven consecutive days"])
    assert check(operations, texts=["tidak masuk kerja lebih dari tujuh hari"])
    with pytest.raises(SurfaceRefused, match="lack: 7"):
        check(operations, texts=["away from work for more than seventy days"])


def test_chart_rows_of_unordered_categories_rank_largest_first_and_tables_keep_order() -> None:
    result = found("q1", ["Primary", "Special", "Secondary"], [4.0, 10.1, 5.5])
    result["columns"][0]["type"] = "category"
    ranked = datasets.prepared(result)
    assert [row["school_type"] for row in ranked["rows"]] == ["Special", "Secondary", "Primary"]
    assert [row["school_type"] for row in ranked["table"]] == ["Primary", "Special", "Secondary"]
    result["columns"][0]["type"] = "period"
    assert datasets.prepared(result)["rows"][0]["school_type"] == "Primary"


def test_percentages_on_a_hundred_scale_are_not_drawn_as_fractions() -> None:
    with pytest.raises(SurfaceRefused, match="already on a 0 to 100 scale"):
        check(chart(chartType="bar", yAxis={"min": 0}, format="percent"))
    assert check(chart(chartType="bar", yAxis={"min": 0, "label": "Sessions missed (%)"}))


def test_a_reshaped_view_keeps_its_values_unit() -> None:
    result = {
        "key": "q3",
        "columns": [
            {"name": "school", "role": "label", "label": "School", "type": "category"},
            {
                "name": "v17",
                "role": "value",
                "label": "Rate",
                "type": "percent",
                "period": "2017/18",
            },
            {
                "name": "v18",
                "role": "value",
                "label": "Rate",
                "type": "percent",
                "period": "2018/19",
            },
        ],
        "rows": [["Primary", 4.2, 4.0], ["Special", 10.2, 10.1]],
        "truncated": False,
    }
    queries = datasets.with_turns({"q3": datasets.prepared(result)})
    assert queries["q3_periods"]["profile"]["Special"]["kind"] == "percent"
    line = chart(chartType="line", data={"@path": "/q3_periods"}, xKey="period", format="percent")
    line[0]["createSurface"]["components"][0]["series"] = ["Special", "Primary"]
    with pytest.raises(SurfaceRefused, match="already on a 0 to 100 scale"):
        check(line, queries)


def test_a_later_operation_replaces_a_component_by_its_id() -> None:
    title = {"id": "title", "component": "Title", "text": "Absence by school type"}
    plot = chart(chartType="bar", yAxis={"min": 0})[0]["createSurface"]["components"][0] | {
        "id": "plot"
    }
    root = {"id": "root", "component": "Column", "children": ["title", "plot"]}
    update = {"surfaceId": "absence", "components": [root, title, plot]}
    streamed = [
        {"version": "1.0", "createSurface": {"surfaceId": "absence", "components": [root]}},
        {"version": "1.0", "updateComponents": update},
    ]
    assert [n["id"] for n in surfaces.components(check(streamed))] == ["root", "title", "plot"]
    # A component named twice in one operation is replaced, as A2UI adds or replaces by id.
    retitled = {**title, "text": "Absence rates by school type"}
    update["components"] = [root, title, plot, retitled]
    nodes = surfaces.components(check(streamed))
    assert [n["id"] for n in nodes] == ["root", "title", "plot"]
    assert nodes[1]["text"] == "Absence rates by school type"


def test_a_chart_draws_series_of_one_unit_also_from_a_mixed_columns_turned_view() -> None:
    measures = [
        ("Number of schools", "count", [16780.0, 1028.0]),
        ("Overall absence", "percent", [4.0, 10.1]),
    ]
    rows = [
        [10 + 2 * m + s, school, measure, values[s], str(values[s])]
        for m, (measure, _, values) in enumerate(measures)
        for s, school in enumerate(["Primary", "Special"])
    ]
    result = {
        "key": "q6",
        "columns": [
            {"name": "_row", "role": "row", "label": "_row", "places": None},
            {"name": "school", "role": "label", "label": "School", "type": "category"},
            {"name": "measure", "role": "label", "label": "Measure", "type": "text"},
            {"name": "value", "role": "value", "label": "2018/19", "type": "mixed", "places": 1},
            {"name": "value_shown", "role": "shown", "label": "2018/19", "places": None},
        ],
        "rows": rows,
        "row_meta": {
            str(row[0]): {"kind": "data", "unit": measures[(row[0] - 10) // 2][1]} for row in rows
        },
        "truncated": False,
    }
    queries = datasets.with_turns({"q6": datasets.prepared(result)})
    bars = chart(chartType="bar", yAxis={"min": 0}, data={"@path": "/q6_by_measure"}, xKey="school")
    bars[0]["createSurface"]["components"][0]["series"] = ["Number of schools", "Overall absence"]
    with pytest.raises(SurfaceRefused, match="hold count and percent values"):
        check(bars, queries)
    bars[0]["createSurface"]["components"][0]["series"] = ["Overall absence"]
    assert check(bars, queries)
    bars[0]["createSurface"]["components"][0]["series"] = ["Number of schools"]
    with pytest.raises(SurfaceRefused, match='thousands grouped: set "format":"number"'):
        check(bars, queries)
    bars[0]["createSurface"]["components"][0]["format"] = "number"
    assert check(bars, queries)
    bars[0]["createSurface"]["components"][0]["showValueLabels"] = True
    with pytest.raises(SurfaceRefused, match="shorten counts of 10,000"):
        check(bars, queries)


def test_several_charts_each_carry_a_title() -> None:
    plot = chart(chartType="bar", yAxis={"min": 0})[0]["createSurface"]["components"][0]
    grid = {"id": "root", "component": "Grid", "columns": 2, "children": ["a", "b"]}
    first, second = plot | {"id": "a", "title": "Rate"}, plot | {"id": "b"}
    operations = [
        {"version": "1.0", "createSurface": {"surfaceId": "s", "components": [grid, first, second]}}
    ]
    with pytest.raises(SurfaceRefused, match="a title naming its measure: b"):
        check(operations)
    second["title"] = "Rate again"
    assert check(operations)


def test_horizontal_bars_get_room_for_every_row() -> None:
    labels = [f"Reason {n}" for n in range(26)]
    many = {"q1": datasets.prepared(found("q1", labels, [float(n + 1) for n in range(26)]))}
    bars = chart(chartType="bar", layout="horizontal", yAxis={"min": 0}, series=["rate", "rate"])
    node = check(bars, many)[0]["createSurface"]["components"][0]
    assert node["height"] == 60 + (28 + 14) * 26
    assert (
        "height"
        not in check(chart(chartType="bar", yAxis={"min": 0}))[0]["createSurface"]["components"][0]
    )
    bars[0]["createSurface"]["components"][0]["height"] = 300
    assert check(bars, many)[0]["createSurface"]["components"][0]["height"] == 300


def test_a_chart_names_each_category_once() -> None:
    twice = {"q1": datasets.prepared(found("q1", ["Illness", "Illness", "Late"], [49.0, 4.1, 1.1]))}
    with pytest.raises(SurfaceRefused, match="repeat Illness"):
        check(chart(chartType="bar", yAxis={"min": 0}), twice)


def test_a_bound_percentage_shows_its_sign() -> None:
    cell = {"@path": "/q1_table/0/rate"}
    figure = [{"id": "root", "component": "Text", "text": cell}]
    operations = [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": figure}}]
    with pytest.raises(SurfaceRefused, match="Write % beside the figure from rate"):
        check(operations)
    figure.append({"id": "unit", "component": "Text", "text": "Absence (%)"})
    figure[0] = {"id": "root", "component": "Row", "children": ["value", "unit"]}
    figure.append({"id": "value", "component": "Text", "text": cell})
    assert check(operations)


@pytest.mark.parametrize(
    "operations",
    [
        ["createSurface"],
        [{"version": "1.0", "createSurface": "absence"}],
        [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": ["root"]}}],
        [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": [{"id": "root"}]}}],
        [
            {
                "version": "1.0",
                "createSurface": {"surfaceId": "s", "dataModel": [], "components": []},
            }
        ],
        chart(chartType="bar", yAxis="from zero"),
        chart(chartType="bar", yAxis={"min": 0}, series=[3]),
    ],
)
def test_a_malformed_surface_is_refused_with_a_reason(operations: list) -> None:
    with pytest.raises(SurfaceRefused):
        check(operations)


def test_a_drawing_leaves_its_boxes_open_and_uses_colours_the_renderer_knows() -> None:
    def drawing(fill: str, text: str) -> list[dict]:
        box = {"x": 10, "y": 10, "width": 200, "height": 40, "fill": fill, "stroke": "tertiary"}
        label = {"x": 110, "y": 35, "text": "Reportable", "size": 13, "fill": text}
        node = {"id": "root", "component": "Svg", "viewBox": "0 0 340 60", "rects": [box]}
        node["texts"] = [label]
        return [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": [node]}}]

    assert check(drawing("none", "info"))
    with pytest.raises(SurfaceRefused, match='"fill":"none"'):
        check(drawing("default", "info"))
    with pytest.raises(SurfaceRefused, match="surface is not a colour"):
        check(drawing("none", "surface"))


def test_a_pie_keeps_the_legend_that_names_its_parts() -> None:
    assert check(chart(chartType="donut"))
    with pytest.raises(SurfaceRefused, match="names its parts only in the legend"):
        check(chart(chartType="donut", showLegend=False))


def test_a_drawing_keeps_its_boxes_and_labels_apart() -> None:
    def drawing(second_x: int, label_x: int) -> list[dict]:
        boxes = [{"x": 100, "y": 150, "width": 140, "height": 50, "fill": "none"}]
        boxes.append({"x": second_x, "y": 150, "width": 90, "height": 46, "fill": "none"})
        texts = [{"x": 170, "y": 180, "text": "Reportable injury?", "size": 13, "anchor": "middle"}]
        texts.append({"x": label_x, "y": 180, "text": "No", "size": 10, "anchor": "start"})
        node = {"id": "root", "component": "Svg", "viewBox": "0 0 340 220", "rects": boxes}
        node["texts"] = texts
        return [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": [node]}}]

    assert check(drawing(second_x=245, label_x=246))
    with pytest.raises(
        SurfaceRefused, match="Keep the rect at 100,150 and the rect at 60,150 apart"
    ):
        check(drawing(second_x=60, label_x=246))
    with pytest.raises(SurfaceRefused, match="the text 'No' apart"):
        check(drawing(second_x=245, label_x=114))


def test_a_dash_between_numbers_is_no_minus_sign() -> None:
    text = "From 2014-2018 it fell by -0.4 points, as COVID-19 closed schools (−1 not counted)."
    assert surfaces.numbers_in(text) == {"2014", "2018", "-0.4", "19", "1"}
