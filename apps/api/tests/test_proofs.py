"""The row roles and groups that a worksheet table's exact sums prove."""

import pytest
from table_specs import read, role, sheet, table

from knowledge_assistant.tables.observations import observed
from knowledge_assistant.tables.structure import RowRole

LEVELS = [role("A", "category", "Level"), role("B", "category", "Industry")]
COUNTS = [role("C", "count", "Deaths"), role("D", "count", "Injuries")]
EVERY = RowRole(role="total", level=0, rows=[2], column="", text="")


def stored(rows: list[list], columns: list, roles: list[RowRole]) -> dict[int, tuple]:
    """Each stored row's kind and group, read from a table filling its sheet."""
    last = f"{'ABCDE'[len(rows[0]) - 1]}{len(rows)}"
    [found] = read(sheet(rows), table(f"A1:{last}", columns, rows=roles))
    return {row["_row"]: (row["row_kind"], row["row_group"]) for row in observed(found).rows}


def test_rows_of_zeros_add_up_no_others() -> None:
    rows = [["Level", "Industry", "Deaths", "Injuries"], ["All", "Every industry", 8, 15]]
    rows += [["Section", "Farming", 3, 9], ["Division", "Crops", 1, 4], ["Division", "Fish", 2, 5]]
    rows += [["Section", "Mining", 5, 6], ["Division", "Coal", 5, 6], ["Section", "Homes", 0, 0]]
    rows += [["Division", "Cooks", 0, 0], ["Division", "Maids", 0, 0]]
    found = stored(rows, [*LEVELS, *COUNTS], [EVERY])
    assert [found[row][0] for row in (3, 8, 9, 10)] == ["subtotal", "subtotal", "data", "data"]


# A specification can give no groups, or place the first inside the row adding it up alone.
@pytest.mark.parametrize("levels", [{}, {1: [3, 5, 8, 10], 2: [6]}])
def test_a_group_that_adds_up_the_groups_after_it_holds_them(levels: dict) -> None:
    rows = [["Level", "Industry", "Deaths", "Injuries"], ["All", "Every industry", 9, 30]]
    rows += [["Section", "Farming", 2, 10], ["Division", "Crops", 2, 10]]
    rows += [["Section", "Offices and schools", 5, 12], ["Section", "Offices", 4, 5]]
    rows += [["Division", "Law", 4, 5], ["Section", "Schools", 1, 7], ["Division", "Primary", 1, 7]]
    rows += [["Section", "Mining", 2, 8], ["Division", "Coal", 2, 8]]
    given = [
        RowRole(role="group", level=level, rows=at, column="", text="")
        for level, at in levels.items()
    ]
    found = stored(rows, [*LEVELS, *COUNTS], [EVERY, *given])
    joined = "Section Offices and schools"
    assert found[5] == ("subtotal", joined)
    assert found[7] == ("data", f"{joined} · Section Offices")
    assert found[9] == ("data", f"{joined} · Section Schools")
    assert found[11] == ("data", "Section Mining")


def _unknown_industry(kind: str, injuries: int) -> tuple[list[list], list[RowRole]]:
    """Two years whose last row names no industry known and alone holds what the others lack."""
    if kind == "level":
        rows = [["Year", "Level", "Industry", "Injuries"]]
        for year, unknown in (("2020", 0), ("2021", injuries)):
            rows += [[year, "All", "Every industry", 9 + unknown], [year, "Section", "Farming", 9]]
            rows += [[year, "Division", "Crops", 4], [year, "Division", "Fish", 5]]
            rows += [[year, "Section", "Unknown", unknown]]
        totals = [("B", "All", "total"), ("B", "Section", "subtotal")]
    else:
        rows = [["Year", "Industry", "Kind", "Injuries"]]
        for year, unknown in (("2020", 0), ("2021", injuries)):
            rows += [[year, "Every industry", "All kinds", 9 + unknown]]
            rows += [[year, "Farming", "All kinds", 9], [year, "Farming", "Falls", 4]]
            rows += [[year, "Farming", "Burns", 5], [year, "Unknown", "All kinds", unknown]]
        totals = [("B", "Every industry", "total"), ("C", "All kinds", "total")]
    roles = [RowRole(role=r, level=0, rows=[], column=c, text=t) for c, t, r in totals]
    return rows, roles


@pytest.mark.parametrize("kind", ["level", "label"])
def test_a_marked_row_alone_holding_what_the_data_rows_lack_is_data(kind: str) -> None:
    rows, roles = _unknown_industry(kind, 1)
    columns = [
        role("A", "period", "Year"),
        role("B", "category", "One"),
        role("C", "category", "Two"),
    ]
    found = stored(rows, [*columns, role("D", "count", "Injuries")], roles)
    assert found[6][0] == found[11][0] == "data"
    assert sum(rows[row - 1][3] for row in found if row > 6 and found[row][0] == "data") == 10
    # It stands in no group of the row above it.
    assert "Farming" not in (found[11][1] or "")


def test_a_marked_row_that_data_rows_make_up_stays_marked_whatever_the_total_lacks() -> None:
    rows = [["Industry", "Kind", "Injuries"], ["Every industry", "All kinds", 12]]
    rows += [["Farming", "All kinds", 3], ["Farming", "Falls", 3], ["Mining", "All kinds", 6]]
    rows += [["Mining", "Falls", 4], ["Mining", "Burns", 2]]
    roles = [
        RowRole(role="total", level=0, rows=[], column=column, text=text)
        for column, text in (("A", "Every industry"), ("B", "All kinds"))
    ]
    columns = [role("A", "category", "Industry"), role("B", "category", "Kind")]
    found = stored(rows, [*columns, role("C", "count", "Injuries")], roles)
    assert [found[row][0] for row in (2, 3, 5)] == ["total"] * 3


@pytest.mark.parametrize(
    ("label", "deaths", "injuries", "kind"),
    [
        # Every group but the first, added up again below them.
        ("Minority groups", 5, 9, "subtotal"),
        # A row the total leaves out, whose figures no rows above it add up to.
        ("Counted elsewhere", 6, 9, "data"),
    ],
)
def test_a_data_row_is_a_subtotal_when_it_repeats_the_rows_above_it(
    label: str, deaths: int, injuries: int, kind: str
) -> None:
    rows = [["Level", "Industry", "Deaths", "Injuries"], ["All", "Every group", 13, 30]]
    rows += [["Group", "Largest", 7, 20], ["Group", "Second", 2, 4], ["Group", "Third", 3, 5]]
    rows += [["Group", label, deaths, injuries], ["Group", "Unknown", 1, 1]]
    found = stored(rows, [*LEVELS, *COUNTS], [EVERY])
    assert found[6][0] == kind
    assert [found[row][0] for row in (3, 4, 5, 7)] == ["data"] * 4


def test_one_figure_that_fits_by_chance_proves_no_repetition() -> None:
    rows = [["Level", "Industry", "Deaths"], ["All", "Every group", 5]]
    rows += [["Group", "First", 2], ["Group", "Second", 3], ["Group", "Third", 5]]
    found = stored(rows, [*LEVELS, COUNTS[0]], [EVERY])
    assert found[5][0] == "data"


def test_a_total_under_a_heading_keeps_its_group_when_the_next_block_adds_up_to_it_too() -> None:
    rows = [["Pupils by", "Group", "Primary", "Secondary"], ["Language"]]
    rows += [[None, "English", 5, 4], [None, "Other", 3, 2], [None, "Total", 8, 6], ["Support"]]
    rows += [[None, "Plan", 1, 1], [None, "No plan", 7, 5], [None, "Total", 8, 6]]
    roles = [RowRole(role="group", level=1, rows=[2, 6], column="", text="")]
    roles.append(RowRole(role="subtotal", level=0, rows=[5, 9], column="", text=""))
    found = stored(rows, [*LEVELS, *COUNTS], roles)
    assert found[5] == ("subtotal", "Language") and found[9] == ("subtotal", "Support")


def test_levels_under_a_heading_stand_inside_its_group() -> None:
    rows: list[list] = [["Level", "Industry", "Deaths", "Injuries"]]
    for region, base in (("North", 1), ("South", 4)):
        rows += [[region], ["Section", "Farming", 3 * base, 5 * base]]
        rows += [["Division", "Crops", base, base], ["Division", "Fish", 2 * base, 4 * base]]
        rows += [["Section", "Mining", base, base], ["Division", "Coal", base, base]]
    group = RowRole(role="group", level=1, rows=[2, 8], column="", text="")
    found = stored(rows, [*LEVELS, *COUNTS], [group])
    assert found[3] == ("subtotal", "North · Section Farming")
    assert found[13] == ("data", "South · Section Mining")


REGIONS = [role("A", "category", "Area"), role("B", "count", "X"), role("C", "count", "Y")]


def _regions(*roles: RowRole) -> dict[int, tuple]:
    rows = [["Area", "X", "Y"], ["England", 30, 60], ["West", 12, 24], ["Leeds", 5, 10]]
    rows += [["York", 7, 14], ["London", 18, 36], ["Inner", 8, 16], ["Camden", 8, 16]]
    rows += [["Outer", 10, 20], ["Barnet", 10, 20]]
    return stored(rows, REGIONS, [EVERY, *roles])


def _group(level: int, *rows: int) -> RowRole:
    return RowRole(role="group", level=level, rows=list(rows), column="", text="")


def test_a_group_row_that_adds_up_its_own_rows_is_a_subtotal_without_being_named_one() -> None:
    found = _regions(_group(1, 3, 6), _group(2, 7, 9))
    assert [found[row][0] for row in (3, 6, 7, 9)] == ["subtotal"] * 4
    assert [found[row][0] for row in (4, 5, 8, 10)] == ["data"] * 4


def test_sums_place_groups_the_reading_put_beside_the_one_holding_them() -> None:
    # The total of everything needs no group, and London holds the two groups after it.
    found = _regions(_group(1, 2, 3, 6, 7, 9))
    assert found[2] == ("total", None)
    assert found[8] == ("data", "London · Inner") and found[10] == ("data", "London · Outer")


def test_a_group_without_rows_that_no_sum_explains_is_refused_with_both_cures() -> None:
    with pytest.raises(ValueError, match="rows 5 are followed .* a deeper level .* no group role"):
        _regions(_group(1, 3, 5, 6), _group(2, 7, 9))
