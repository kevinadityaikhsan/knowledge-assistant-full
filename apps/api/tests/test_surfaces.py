"""A visual answer's surface draws only checked components and the answer's own query data."""

import json
from pathlib import Path

import pytest

from knowledge_assistant.visualizations import datasets, surfaces, visual_agent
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
    assert model["q1"][2] == {"school_type": "Primary", "rate": 4.0, "rate_shown": "4.0"} | {
        "_name": "Primary"
    }
    assert model["q1"][0]["rate_shown"] == "10.1" and "_labels" in model["q1"][0]
    activity = surfaces.activity(operations, "copilotkit/standard@1")
    assert activity["id"] == "genui:absence" and activity["activityType"] == "generative-ui-surface"
    assert activity["content"]["status"] == "ready" and activity["content"]["target"] == "chat"


@pytest.mark.parametrize(
    ("props", "reason"),
    [
        ({"chartType": "bar", "yAxis": {"min": 4}}, "set yAxis.min to 0"),
        ({"chartType": "pie", "series": ["nope"]}, "has no column nope"),
        ({"chartType": "bubble"}, "chartType"),
        ({"data": [{"school_type": "Special", "rate": 12}]}, "Bind a Chart's data"),
        ({"colour": "red"}, "Chart has no prop colour"),
        ({"series": ["school_type"], "yAxis": {"min": 0}}, "school_type holds text"),
    ],
)
def test_a_chart_that_misleads_or_breaks_the_catalog_is_refused(props: dict, reason: str) -> None:
    with pytest.raises(SurfaceRefused, match=reason):
        check(chart(**props))


def test_bars_of_changes_below_and_above_zero_keep_zero_on_their_axis() -> None:
    changes = {
        "q1": datasets.prepared(found("q1", ["Health", "Retail", "Making"], [2.6, -2.0, -2.4]))
    }
    assert check(chart(chartType="bar"), changes)
    with pytest.raises(SurfaceRefused, match="cuts off values"):
        check(chart(chartType="bar", yAxis={"min": 0}), changes)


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
    periods = found("q1", ["A", "B"], [4.0, 5.5])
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


def test_a_total_repeated_beside_each_kind_leaves_the_yearly_values_a_line_per_kind() -> None:
    result = {
        "key": "q4",
        "columns": [
            {"name": "kind", "role": "label", "label": "Kind", "places": None},
            {"name": "year", "role": "label", "label": "Year", "type": "period", "places": None},
            {"name": "deaths", "role": "value", "label": "Deaths", "places": 0},
            {"name": "total", "role": "value", "label": "Total", "places": 0},
        ],
        "rows": [["Fall", "2023", 4, 9], ["Fall", "2024", 5, 9], ["Hit", "2023", 3, 5]]
        + [["Hit", "2024", 2, 5]],
        "truncated": False,
    }
    turned = datasets.with_turns({"q4": datasets.prepared(result)})["q4_by_kind"]
    assert turned["rows"] == [
        {"year": "2023", "Fall": "4", "Hit": "3"},
        {"year": "2024", "Fall": "5", "Hit": "2"},
    ]


def test_chart_rows_name_themselves_and_their_columns_for_a_reader() -> None:
    result = {
        "key": "q1",
        "columns": [
            {"name": "region", "role": "label", "label": "Region"},
            {"name": "area", "role": "label", "label": "Area"},
            {"name": "year", "role": "label", "label": "Year", "type": "period"},
            {"name": "rate", "role": "value", "label": "Absence rate", "type": "percent"}
            | {"period": "2018/19"},
            {"name": "lost_days", "role": "value", "label": "", "type": "measure", "unit": "days"},
        ],
        "rows": [["North", "Leeds", "2019", 5.5, 3], ["North", "York", "2019", 4.5, 2]],
        "truncated": False,
    }
    rows = datasets.chart_rows(datasets.prepared(result))
    # Only the labels that tell the rows apart name them.
    assert [row["_name"] for row in rows] == ["Leeds", "York"]
    assert rows[0]["_labels"] | {"region": "", "area": "", "year": ""} == {
        "region": "",
        "area": "",
        "year": "",
        "rate": "Absence rate, 2018/19 (%)",
        "lost_days": "Lost days (days)",
    }
    assert "_labels" not in rows[1]


def test_bars_of_more_categories_than_a_reader_follows_are_refused() -> None:
    areas = [f"Area {n}" for n in range(51)]
    queries = {"q1": datasets.prepared(found("q1", areas, [float(n) for n in range(51)]))}
    with pytest.raises(SurfaceRefused, match="51 rows make too many bars"):
        check(chart(chartType="bar"), queries)
    check(chart(chartType="scatter", xKey="rate"), queries)
    queries["q1"]["rows"].pop()
    check(chart(chartType="bar"), queries)


def test_each_of_several_values_over_periods_has_a_line_per_kind() -> None:
    result = {
        "key": "q4",
        "columns": [
            {"name": "kind", "role": "label", "label": "Kind", "places": None},
            {"name": "year", "role": "label", "label": "Year", "type": "period", "places": None},
            {"name": "deaths", "role": "value", "label": "Deaths", "type": "count", "places": 0},
            {"name": "share", "role": "value", "label": "Share", "type": "percent", "places": 1},
        ],
        "rows": [["Fall", "2023", 4, 57.1], ["Fall", "2024", 5, 71.4], ["Hit", "2023", 3, 42.9]],
        "truncated": False,
    }
    queries = datasets.with_turns({"q4": datasets.prepared(result)})
    assert list(queries) == ["q4", "q4_deaths_by_kind", "q4_share_by_kind"]
    assert queries["q4_share_by_kind"]["rows"] == [
        {"year": "2023", "Fall": "57.1", "Hit": "42.9"},
        {"year": "2024", "Fall": "71.4", "Hit": ""},
    ]
    share = chart(chartType="line", data={"@path": "/q4"}, xKey="year", series=["share"])
    with pytest.raises(SurfaceRefused, match="repeat 2023.* its view /q4_share_by_kind"):
        check(share, queries)
    kinds = [{c.get("type") for c in q["columns"][1:]} for q in list(queries.values())[1:]]
    assert kinds == [{"count"}, {"percent"}]
    # Without periods there is no line to draw, and a wide table would be turned many times.
    result["columns"][1]["type"] = "category"
    assert list(datasets.with_turns({"q4": datasets.prepared(result)})) == ["q4"]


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


def test_one_value_by_a_label_and_a_period_keeps_the_periods_as_rows() -> None:
    found = absence_types()
    found["columns"][2] |= {"name": "period", "label": "Period", "type": "period"}
    queries = datasets.with_turns({"q4": datasets.prepared(found)})
    assert [row["period"] for row in queries["q4_by_school"]["rows"]] == [
        "Overall",
        "Authorised",
        "Unauthorised",
    ]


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


def table_one_one(names: list[str]) -> dict:
    """Table 1.1's mixed column: counts and rates in one value column, each row with its unit."""
    rows = {
        "schools": [12, "Number of schools", 21214.0, "21,214"],
        "overall": [17, "Overall absence", 4.7, "4.7"],
        "persistent": [18, "Persistent absence", 10.9, "10.9"],
    }
    units = {"schools": "count", "overall": "percent", "persistent": "percent"}
    return {
        "key": "q5",
        "columns": [
            {"name": "_row", "role": "row", "label": "_row", "places": None},
            {"name": "measure", "role": "label", "label": "Measure", "places": None},
            {"name": "value", "role": "value", "label": "2018/19", "type": "mixed", "places": 1},
            {"name": "value_shown", "role": "shown", "label": "2018/19", "places": None},
        ],
        "rows": [rows[name] for name in names],
        "row_meta": {str(rows[name][0]): {"kind": "data", "unit": units[name]} for name in names},
        "truncated": False,
    }


def test_a_mixed_column_is_drawn_at_each_cells_decimals_and_one_unit_per_chart() -> None:
    mixed = {"q5": datasets.prepared(table_one_one(["schools", "overall"]))}
    assert [row["value"] for row in mixed["q5"]["rows"]] == ["21214", "4.7"]
    assert mixed["q5"]["profile"]["value"]["units"] == ["count", "percent"]
    bars = chart(chartType="bar", yAxis={"min": 0}, data={"@path": "/q5"}, xKey="measure")
    bars[0]["createSurface"]["components"][0]["series"] = ["value"]
    with pytest.raises(SurfaceRefused, match="holds count and percent rows"):
        check(bars, mixed)
    rates = {"q5": datasets.prepared(table_one_one(["overall", "persistent"]))}
    assert check(bars, rates)


def school_rows(groups: bool = False) -> dict:
    """Table 1.1's rows as a query returns them, each school's count and rates after a total."""
    label = {"role": "label", "type": "category", "places": None}
    rates = {"Primary": [4.0, 2.9], "Special": [10.1, 7.8]}
    rows = [[1, "", "Number of schools", "", 21214.0, "21,214"]]
    for at, (school, values) in enumerate(rates.items()):
        rows += [[10 * at + 12, school, "Number of schools", "", 16780.0, "16,780"]]
        rows += [
            [10 * at + 13 + n, school, "Sessions missed (%)", kind, value, str(value)]
            for n, (kind, value) in enumerate(zip(["Overall", "Authorised"], values, strict=True))
        ]
    columns = [
        {"name": "_row", "role": "row", "label": "_row", "places": None},
        {**label, "name": "school", "label": "School"},
        {**label, "name": "measure", "label": "Measure"},
        {**label, "name": "kind", "label": "Absence type"},
        {"name": "value", "role": "value", "label": "2018/19", "type": "mixed", "places": 1},
        {"name": "value_shown", "role": "shown", "label": "2018/19", "places": None},
    ]
    if groups:
        columns.insert(1, {**label, "name": "row_group", "label": "Group"})
        rows = [[row[0], row[1], *row[1:]] for row in rows]
    units = {row[0]: "percent" if "." in row[-1] else "count" for row in rows}
    return {
        "key": "q7",
        "columns": columns,
        "rows": rows,
        "row_meta": {
            str(at): {"kind": "total" if at == 1 else "data", "unit": unit}
            for at, unit in units.items()
        },
        "truncated": False,
    }


@pytest.mark.parametrize("groups", [False, True])
def test_rows_that_mix_units_are_charted_one_unit_at_a_time(groups: bool) -> None:
    queries = datasets.with_turns({"q7": datasets.prepared(school_rows(groups))})
    # A total row has no school to name it, and a group repeating the school names nothing more.
    assert queries["q7_percent_by_kind"]["rows"] == [
        {"school": "Special", "Overall": "10.1", "Authorised": "7.8"},
        {"school": "Primary", "Overall": "4.0", "Authorised": "2.9"},
    ]
    assert [row["school"] for row in queries["q7_count"]["rows"]] == ["Primary", "Special"]
    bars = chart(chartType="bar", yAxis={"min": 0}, xKey="school")
    node = bars[0]["createSurface"]["components"][0]
    node |= {"data": {"@path": "/q7_percent_by_kind"}, "series": ["Overall", "Authorised"]}
    assert check(bars, queries)
    node |= {"data": {"@path": "/q7"}, "series": ["value"]}
    with pytest.raises(SurfaceRefused, match="path with _count or _percent after the query's key"):
        check(bars, queries)
    cell = {"id": "root", "component": "Text", "text": {"@path": "/q7_percent_table/0/value"}}
    figure = [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": [cell]}}]
    with pytest.raises(SurfaceRefused, match="Write % beside the figure from value"):
        check(figure, queries)


def test_a_total_the_sheet_names_is_charted_beside_its_parts() -> None:
    result = school_rows()
    result["rows"][0][1] = "All schools"
    queries = datasets.with_turns({"q7": datasets.prepared(result)})
    named = [(row["school"], row["value"]) for row in queries["q7_count"]["rows"]]
    assert named == [("All schools", "21214"), ("Primary", "16780"), ("Special", "16780")]


def test_rows_of_one_unit_or_only_totals_are_not_taken_apart() -> None:
    rates = datasets.prepared(table_one_one(["overall", "persistent"]))
    assert list(datasets.with_turns({"q5": rates})) == ["q5"]
    totals = table_one_one(["schools", "overall"])
    for meta in totals["row_meta"].values():
        meta["kind"] = "total"
    assert list(datasets.with_turns({"q5": datasets.prepared(totals)})) == ["q5"]


def test_a_chart_of_one_row_is_refused() -> None:
    one = {"q1": datasets.prepared(found("q1", ["Special"], [10.1]))}
    with pytest.raises(SurfaceRefused, match="A chart of one row compares nothing"):
        check(chart(chartType="bar", yAxis={"min": 0}), one)


def test_a_mixed_columns_percentage_row_shows_its_sign_and_its_count_row_needs_none() -> None:
    mixed = {"q5": datasets.prepared(table_one_one(["schools", "overall"]))}

    def figure(row: int) -> list[dict]:
        text = {"id": "root", "component": "Text", "text": {"@path": f"/q5_table/{row}/value"}}
        return [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": [text]}}]

    assert check(figure(0), mixed)
    with pytest.raises(SurfaceRefused, match="Write % beside the figure from value"):
        check(figure(1), mixed)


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


def test_chart_rows_a_query_sorts_by_a_value_keep_its_order() -> None:
    result = found("q1", ["Primary", "Secondary", "Special"], [4.0, 5.5, 10.1])
    result["columns"][0]["type"] = "category"
    rising, falling = ["Primary", "Secondary", "Special"], ["Special", "Secondary", "Primary"]
    for sorted_by, order in (("rate", rising), ("school_type", falling), ("", falling)):
        rows = datasets.prepared({**result, "sorted_by": sorted_by})["rows"]
        assert [row["school_type"] for row in rows] == order


def test_chart_rows_rank_by_their_first_value_and_labels_keep_their_own_text() -> None:
    result = found(
        "q1", ["Primary [Note 10]", "Regulation (4)", "Regulation (12)"], [4.0, 10.1, 5.5]
    )
    result["columns"][0]["type"] = "category"
    result["columns"].append({**result["columns"][1], "name": "late", "label": "Late"})
    for row, late in zip(result["rows"], [9.0, 1.0, 2.0], strict=True):
        row.append(late)
    ranked = datasets.prepared(result)
    labels = ["Regulation (4)", "Regulation (12)", "Primary [Note 10]"]
    assert [row["school_type"] for row in ranked["rows"]] == labels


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
    # A query without a second label has no turned view, so the fault names what can be drawn.
    with pytest.raises(SurfaceRefused, match="repeat Illness.*a scatter of two value columns"):
        check(chart(chartType="bar", yAxis={"min": 0}), twice)


def test_a_chart_cannot_name_rows_without_a_label() -> None:
    result = found("q1", ["White", "", ""], [5.8, 16.5, 14.5])
    unnamed = {"q1": datasets.prepared(result)}
    with pytest.raises(SurfaceRefused, match="2 rows of q1 have no school_type"):
        check(chart(chartType="bar", yAxis={"min": 0}), unnamed)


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
    # The visual agent's call is refused alike, as any other error would end the whole answer.
    call = {"name": visual_agent.RENDER_TOOL, "args": {"operations": operations}, "id": "c"}
    with pytest.raises(SurfaceRefused):
        visual_agent._operations(call, {"catalog": CATALOG}, {"q1": ABSENCE}, set())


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
    assert surfaces.numbers_in("2014/15 -2018/19") == {"2014", "15", "2018", "19"}
    assert surfaces.numbers_in("Schools open at 8:30 and 10:05") == {"8.30", "10.05"}


def test_a_template_binding_holds_no_number_a_text_states() -> None:
    text = {"@call": "formatString", "args": {"value": "${/q1_table/0/rate}% in 2018/19"}}
    figure = [{"id": "root", "component": "Text", "text": text}]
    operations = [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": figure}}]
    assert check(operations, texts=["Absence in 2018/19"])
    text["args"]["value"] = "${/q1_table/0/rate}% in 2020/21"
    with pytest.raises(SurfaceRefused, match="lack: 2020"):
        check(operations, texts=["Absence in 2018/19"])


def text(value: str) -> list[dict]:
    """A surface of one text that a template writes."""
    shown = {"@call": "formatString", "args": {"value": value}}
    node = {"id": "root", "component": "Text", "text": shown}
    return [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": [node]}}]


@pytest.mark.parametrize(
    "value",
    [
        "Special ${/q1_table/0/rate}%",
        "Special ${formatNumber(value: /q1_table/0/rate)}%",
        "Special ${ /q1_table/0/rate }%",
    ],
)
def test_a_template_is_filled_with_the_query_it_binds(value: str) -> None:
    model = check(text(value))[0]["createSurface"]["dataModel"]
    assert model["q1_table"][0]["rate"] == "10.1"


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("${/q9_table/0/rate}%", "/q9_table is bound but neither a query"),
        ("${/q1_table/0/share}%", "/q1_table/0/share holds no value"),
        ("${/q1_table/3/rate}%", "/q1_table/3/rate holds no value"),
        ("${/q1_table/0/rate}", "Write % beside the figure"),
    ],
)
def test_a_template_that_would_show_no_number_is_refused(value: str, reason: str) -> None:
    with pytest.raises(SurfaceRefused, match=reason):
        check(text(value))
    assert check(text("\\${/other/rate} is written as it stands"))


def test_a_template_reads_a_path_up_to_its_first_space() -> None:
    spaced = datasets.prepared(found("q1", ["Special"], [10.1]))
    spaced["table"] = [{"Special schools": "10.1"}]
    with pytest.raises(SurfaceRefused, match="/q1_table/0/Special holds no value"):
        check(text("${/q1_table/0/Special schools}%"), {"q1": spaced})


def test_a_bound_cell_the_query_leaves_empty_is_refused() -> None:
    gap = datasets.prepared(found("q1", ["Special", "Primary"], [10.1, None]))
    node = {"id": "root", "component": "Text", "text": {"@path": "/q1_table/1/rate"}}
    unit = {"id": "unit", "component": "Text", "text": "Absence (%)"}
    create = {"surfaceId": "s", "components": [node, unit]}
    operations = [{"version": "1.0", "createSurface": create}]
    with pytest.raises(SurfaceRefused, match="/q1_table/1/rate holds no value"):
        check(operations, {"q1": gap})
    assert check(operations)


@pytest.mark.parametrize(
    "wrong", [{"@path": "share"}, {"@call": "formatString", "args": {"value": "${share}%"}}]
)
def test_a_row_repeated_over_a_query_binds_only_its_columns(wrong: dict) -> None:
    def rates(cell: dict) -> list[dict]:
        components = [
            {"id": "root", "component": "Table", "columns": ["Rate (%)"]},
            {"id": "row", "component": "TableRow", "children": ["rate"]},
            {"id": "rate", "component": "TableCell", "text": cell},
        ]
        components[0]["children"] = {"componentId": "row", "path": "/q1_table"}
        return [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": components}}]

    assert check(rates({"@path": "rate"}))
    with pytest.raises(SurfaceRefused, match="share holds no value"):
        check(rates(wrong))


def test_a_name_holds_no_number_a_text_states() -> None:
    operations = chart(chartType="bar", yAxis={"min": 0})
    operations[0]["createSurface"]["components"][0]["id"] = "chart2019"
    field = {"id": "f", "component": "TextField", "label": "Sessions", "placeholder": "e.g. 250"}
    root = {"id": "root", "component": "Column", "children": ["chart2019", "f"]}
    operations[0]["createSurface"]["components"] += [field, root]
    assert check(operations)


def test_a_value_bound_deep_in_a_prop_is_the_clients_to_fill() -> None:
    def table(columns: list) -> list[dict]:
        node = {"id": "root", "component": "Table", "columns": columns, "rows": [["Special"]]}
        return [{"version": "1.0", "createSurface": {"surfaceId": "s", "components": [node]}}]

    assert check(table([{"label": {"@path": "/q1_table/0/school_type"}}]))
    with pytest.raises(SurfaceRefused, match="Table columns"):
        check(table([{"label": "School type", "align": "left"}]))


def test_a_tables_rows_hold_no_table_parts() -> None:
    cell = {"id": "cell", "component": "TableCell", "children": ["word"]}
    word = {"id": "word", "component": "Text", "text": "Special"}

    def table(**props: object) -> list[dict]:
        node = {"id": "root", "component": "Table", "columns": ["School type"], **props}
        create = {"surfaceId": "s", "components": [node, cell, word]}
        return [{"version": "1.0", "createSurface": create}]

    with pytest.raises(SurfaceRefused, match="never cell"):
        check(table(rows=[[{"componentId": "cell"}]]))
    assert check(table(rows=[[{"componentId": "word"}]]))


def ethnic_groups(rows: list[list]) -> dict:
    """Groups and the groups that divide them, as a sheet nests two label columns."""
    group = {"role": "label", "type": "category", "places": None}
    return {
        "key": "q1",
        "columns": [
            {**group, "name": "broad", "label": "Broad group", "letter": "B", "parent": ""},
            {**group, "name": "detailed", "label": "Group", "letter": "C", "parent": "B"},
            {"name": "rate", "role": "value", "label": "Rate", "type": "percent", "places": 1},
        ],
        "rows": rows,
        "truncated": False,
    }


PARTS = [["White", "Irish", 6.2], ["White", "Gypsy / Roma", 14.5], ["Chinese", None, 2.2]]


def test_a_group_the_sheet_never_divides_is_charted_by_its_own_name() -> None:
    query = datasets.prepared(ethnic_groups(PARTS))
    ranked = [(row["detailed"], row["rate"]) for row in query["rows"]]
    assert ranked == [("Gypsy / Roma", "14.5"), ("Irish", "6.2"), ("Chinese", "2.2")]
    assert check(chart(chartType="bar", xKey="detailed", yAxis={"min": 0}), {"q1": query})
    # A table keeps the sheet's own empty cell and order.
    assert [row["detailed"] for row in query["table"]] == ["Irish", "Gypsy / Roma", ""]
    # The broad group names no row further, so the two labels are not turned against each other.
    assert list(datasets.with_turns({"q1": query})) == ["q1"]


def test_a_divided_groups_subtotal_is_not_charted_beside_its_parts() -> None:
    query = datasets.prepared(ethnic_groups([["White", None, 5.8], *PARTS]))
    with pytest.raises(SurfaceRefused, match="1 rows of q1 have no detailed"):
        check(chart(chartType="bar", xKey="detailed", yAxis={"min": 0}), {"q1": query})


def test_parts_named_alike_in_two_groups_keep_their_groups() -> None:
    rows = [["Boys", "Total", 4.0], ["Boys", "Infant", 5.0], ["Girls", "Total", 3.0]]
    query = datasets.prepared(ethnic_groups(rows))
    assert [row["detailed"] for row in query["rows"]] == ["Total", "Infant", "Total"]
