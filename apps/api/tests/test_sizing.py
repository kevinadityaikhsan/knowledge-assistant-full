"""Code sets the sizes and value ranges of a checked surface's charts, never the model."""

import pytest
from test_surfaces import ABSENCE, check, found

from knowledge_assistant.visualizations import datasets, sizing
from knowledge_assistant.visualizations.surfaces import SurfaceRefused


def surface(*components: dict) -> list[dict]:
    create = {"surfaceId": "s", "components": list(components)}
    return [{"version": "1.0", "createSurface": create}]


def line(id_: str, path: str, series: list[str], **props: object) -> dict:
    node = {"id": id_, "component": "Chart", "chartType": "line", "data": {"@path": path}}
    return node | {"xKey": "school_type", "series": series, **props}


def test_a_value_axis_set_too_narrow_is_refused_and_an_unset_one_is_left_to_the_chart() -> None:
    with pytest.raises(SurfaceRefused, match="cuts off values, which run from 4 to 10.1"):
        check(surface(line("root", "/q1", ["rate"], yAxis={"min": 4.5, "max": 11})))
    assert check(surface(line("root", "/q1", ["rate"], yAxis={"min": 4, "max": 11})))
    drawn = check(surface(line("root", "/q1", ["rate"])))
    assert "yAxis" not in drawn[0]["createSurface"]["components"][0]


@pytest.mark.parametrize(("rows", "scrolls"), [(20, False), (21, True)])
def test_a_table_of_more_rows_than_a_screen_shows_scrolls(rows: int, scrolls: bool) -> None:
    areas = [f"Area {n}" for n in range(rows)]
    queries = {"q1": datasets.prepared(found("q1", areas, [float(n) for n in range(rows)]))}
    cell = {"id": "cell", "component": "TableCell", "text": {"@path": "school_type"}}
    row = {"id": "row", "component": "TableRow", "children": ["cell"]}
    table = {"id": "root", "component": "Table", "columns": ["Area"]}
    repeated = table | {"children": {"componentId": "row", "path": "/q1_table"}}
    written = table | {"rows": [[area] for area in areas]}
    for drawn in (surface(repeated, row, cell), surface(written)):
        node = check(drawn, queries)[0]["createSurface"]["components"][0]
        assert node.get("stickyHeader", False) is scrolls


def test_a_stacked_axis_holds_each_rows_total() -> None:
    parts = found("q2", ["Primary", "Special"], [2.9, 7.8])
    parts["columns"].append({"name": "late", "role": "value", "label": "Late", "type": "percent"})
    parts["rows"] = [["Primary", 2.9, 1.1], ["Special", 7.8, 2.3]]
    queries = {"q2": datasets.prepared(parts)}
    bars = {"chartType": "bar", "stacked": True, "yAxis": {"min": 0, "max": 9}}
    chart = line("root", "/q2", ["rate", "late"], **bars)
    with pytest.raises(SurfaceRefused, match="run from 4 to 10.1"):
        check(surface(chart), queries)


def test_charts_of_one_unit_side_by_side_share_one_range_and_other_units_keep_their_own() -> None:
    other = datasets.prepared(found("q2", ["North", "South"], [3.2, 14.6]))
    counts = found("q3", ["North", "South"], [16780.0, 1028.0], places=0)
    counts["columns"][1]["type"] = "count"
    queries = {"q1": ABSENCE, "q2": other, "q3": datasets.prepared(counts)}
    cell = {"id": "cell", "component": "GridItem", "children": ["b"]}
    grid = {"id": "root", "component": "Grid", "columns": 3, "children": ["a", "cell", "c"]}
    charts = [
        line("a", "/q1", ["rate"], title="Schools"),
        line("b", "/q2", ["rate"], title="Regions"),
        line("c", "/q3", ["rate"], title="Pupils", format="number"),
    ]
    drawn = {
        n["id"]: n
        for n in check(surface(grid, cell, *charts), queries)[0]["createSurface"]["components"]
    }
    # Values from 3.2 to 14.6 take steps of 5, so both charts read from 0 to 15.
    assert drawn["a"]["yAxis"] == drawn["b"]["yAxis"] == {"min": 0, "max": 15}
    assert "yAxis" not in drawn["c"]


@pytest.mark.parametrize(
    ("low", "high", "bounds"),
    [
        (4.0, 10.2, (4.0, 12.0)),
        (0.0, 16780.0, (0.0, 20000.0)),
        (4.5, 4.8, (4.5, 4.8)),
        (5.0, 5.0, (5.0, 6.0)),
    ],
)
def test_a_shared_range_has_round_bounds_that_hold_every_value(
    low: float, high: float, bounds: tuple
) -> None:
    assert sizing._round_range(low, high) == bounds
