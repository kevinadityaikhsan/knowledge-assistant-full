"""Worksheet tables from a model's specification: the compact view, the checks and the reading."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from table_specs import read, role, sheet, table

from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.tables import index, specify
from knowledge_assistant.tables.layout import position
from knowledge_assistant.tables.observations import observed
from knowledge_assistant.tables.structure import Mark, Measure
from knowledge_assistant.tables.view import view
from knowledge_assistant.usage.tracker import UsageTracker

LONG = [["Year", "Industry", "Injuries"]] + [
    [year, industry, n]
    for year in ("2020", "2021 [Note 1] [Note 2]")
    for industry, n in (("All industries", 9), ("Farming", 4), ("Building", 5))
]
COLUMNS = [role("A", "period", "Year"), role("B", "category", "Industry"), role("C", "count", "N")]


def test_a_run_of_alike_rows_shows_its_first_rows_and_its_last_with_every_text_listed() -> None:
    rows = [["Year", "Industry", "Injuries"]] + [[f"Y{n}", "A", n] for n in range(20)]
    rows[8][2] = "[x]"
    shown = view(sheet(rows))
    assert "4: A'Y2' B'A' C=2" in shown and "21: A'Y19'" in shown
    assert "rows 5-20: 16 more rows holding the same columns as row 2" in shown
    assert "\n9: " not in shown and "'Y7'@9" in shown and "'[x]'@9" in shown


def test_a_role_given_by_a_label_text_takes_every_row_reading_it_marks_and_all() -> None:
    marks = [Mark(letter="A", mark=f"[Note {n}]", note=f"note {n}") for n in (1, 2)]
    totals = specify.RowRole(role="total", rows=[], column="B", text="All industries")
    [found] = read(sheet(LONG), table("A1:C7", COLUMNS, rows=[totals], marks=marks))
    kinds = {row["_row"]: row["row_kind"] for row in observed(found).rows}
    assert kinds == {2: "total", 3: "data", 4: "data", 5: "total", 6: "data", 7: "data"}
    assert found.marks["2021 [Note 1] [Note 2]"] == ("2021", "note 1; note 2")
    assert [row["year_a"] for row in observed(found).rows][-1] == "2021"


def test_a_mark_before_punctuation_is_cut_and_a_mark_of_the_header_alone_is_left_out() -> None:
    rows = [["Measure [Note 1]", "N"], ["Days missed (3):", None], ["Ill", 4], ["Away", 5]]
    marks = [Mark(letter="A", mark=m, note="") for m in ("(3)", "[Note 1]")]
    columns = [role("A", "category", "Measure"), role("B", "count", "N")]
    [found] = read(sheet(rows), table("A1:B4", columns, marks=marks))
    assert found.marks == {"Days missed (3):": ("Days missed", "")}


def test_a_heading_group_carries_to_its_rows_and_a_title_and_notes_stay_outside() -> None:
    rows = [["Injuries by area"], ["Area", "Injuries"], ["North"], ["Leeds", 4], ["York", 5]]
    rows += [["South"], ["Kent", 6], [], ["Source: survey"]]
    # Rows given by number take the role whatever column the role also names.
    group = specify.RowRole(role="group", rows=[3, 6], column="A", text="")
    columns = [role("A", "category", "Area"), role("B", "count", "Injuries")]
    [found] = read(sheet(rows), table("A2:B7", columns, header_rows=[2], rows=[group]))
    groups = {row["_row"]: row["row_group"] for row in observed(found).rows}
    assert groups == {4: "North", 5: "North", 7: "South"}
    assert found.layout.title == ["Injuries by area"] and found.layout.notes == ["Source: survey"]


WIDE = [[*row, "Days" if n == 0 else n] for n, row in enumerate(LONG)]
WORDS = [COLUMNS[0], role("B", "count", "B"), COLUMNS[2]]


@pytest.mark.parametrize(
    ("rows", "tables", "fault"),
    [
        (LONG, [table("A1:C7", COLUMNS), table("C5:C7", COLUMNS[2:])], "overlap"),
        (LONG, [table("A1:C4", COLUMNS)], "Numbers in C5:C7 lie outside every table"),
        (WIDE, [table("A1:D7", COLUMNS)], "D2 of A1:D7 holds a number in no listed column"),
        (LONG, [table("A1:C7", WORDS)], "words"),
        (LONG, [table("A2:C7", COLUMNS)], "Start the range of A2:C7 at its first header row, 1"),
        (LONG, [table("A1:C7", COLUMNS[:2])], "holds no data row"),
        (
            [[None, "Area", "N"], ["North"], [None, "Leeds", 4], [None, "York", 5]],
            [table("B1:C4", [role("B", "category", "Area"), role("C", "count", "N")])],
            "A2 hold text left of B1:C4 in its rows",
        ),
    ],
)
def test_a_specification_that_breaks_the_worksheet_is_refused_with_its_fault(
    rows: list, tables: list, fault: str
) -> None:
    with pytest.raises(ValueError, match=fault):
        read(sheet(rows), *tables)


def test_numbers_left_out_with_a_reason_stay_outside_every_table() -> None:
    left = [specify.LeftOut(cell_range="C5:C7", reason="a second block")]
    [found] = read(sheet(LONG), table("A1:C4", COLUMNS), left=left)
    assert sorted(found.layout.rows) == [2, 3, 4]


def test_a_group_followed_by_another_group_and_columns_differing_in_more_than_period() -> None:
    rows = [["Area", "Pupils / Number", "Pupils / Percent"], ["North"], ["South"], ["Kent", 6, 50]]
    groups = specify.RowRole(role="group", rows=[2, 3], column="", text="")
    columns = [role("A", "category", "Area"), role("B", "count", "Pupils")]
    columns.append(role("C", "percent", "Pupils"))
    with pytest.raises(ValueError, match="Group row 2 is followed by no row of its own group"):
        read(sheet(rows), table("A1:C4", columns, rows=[groups]))
    single = specify.RowRole(role="group", rows=[3], column="", text="")
    with pytest.raises(ValueError, match="Columns B, C share a label but differ"):
        read(sheet(rows), table("A1:C4", columns, rows=[single]))
    grid = {position(cell): cell for row in sheet(rows).rows for cell in row}
    spec = specify.SheetSpec(tables=[table("A1:C4", columns, rows=[single])], left_out=[])
    [found] = specify._tables(spec, sheet(rows), grid, strict=False)
    assert [c.label for c in found.columns[1:]] == ["Pupils, Number", "Pupils, Percent"]


def test_rows_that_code_proves_are_sums_of_the_others_take_the_total_role() -> None:
    [found] = read(sheet(LONG), table("A1:C7", COLUMNS))
    assert found.total_rows == {2, 5}


async def test_a_sheet_without_numbers_makes_no_call_and_a_refused_spec_gets_one_correction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = specify.SheetSpec(tables=[table("A1:C7", COLUMNS)], left_out=[])
    bad = specify.SheetSpec(tables=[table("A1:C4", COLUMNS)], left_out=[])
    calls = AsyncMock(side_effect=[bad, good])
    model = SimpleNamespace(ainvoke=calls)
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    assert await specify.specify(sheet([["Notes"], ["Read me"]]), "", UsageTracker()) == []
    assert calls.await_count == 0
    [found] = await specify.specify(sheet(LONG), "", UsageTracker())
    assert sorted(found.layout.rows) == [2, 3, 4, 5, 6, 7]
    assert "lie outside every table" in calls.await_args_list[1].args[0][1][1]


async def test_numbers_a_correction_leaves_outside_every_table_stay_in_the_other_passages(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    short = specify.SheetSpec(tables=[table("A1:C4", COLUMNS)], left_out=[])
    model = SimpleNamespace(ainvoke=AsyncMock(side_effect=[short, short]))
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    found = await specify.specify(sheet(LONG), "", UsageTracker())
    assert sorted(found[0].layout.rows) == [2, 3, 4]
    assert "Numbers in C5:C7 of Sheet lie outside every table" in caplog.text
    rest = [part for part in index.slices([sheet(LONG)], found) if part.region == "other"]
    assert [[cell.text for cell in row] for row in rest[0].rows] == [["9"], ["4"], ["5"]]


async def test_a_correction_that_breaks_the_worksheet_leaves_the_first_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stray = [Mark(letter="B", mark="(9)", note="")]
    first = specify.SheetSpec(tables=[table("A1:C7", COLUMNS, marks=stray)], left_out=[])
    broken = specify.SheetSpec(tables=[table("A1:C7", WORDS)], left_out=[])
    model = SimpleNamespace(ainvoke=AsyncMock(side_effect=[first, broken]))
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    [found] = await specify.specify(sheet(LONG), "", UsageTracker())
    assert sorted(found.layout.rows) == [2, 3, 4, 5, 6, 7]


async def test_a_worksheet_no_answer_specifies_or_too_large_to_view_fails_with_its_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = specify.SheetSpec(tables=[table("A1:C7", WORDS)], left_out=[])
    model = SimpleNamespace(ainvoke=AsyncMock(side_effect=[broken, broken]))
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    with pytest.raises(ApiError, match="could not be read: B2 holds words in a value column"):
        await specify.specify(sheet(LONG, "Injuries"), "", UsageTracker())
    monkeypatch.setattr(specify, "MAX_VIEW_CHARS", 100)
    with pytest.raises(ApiError, match="Worksheet Injuries is too large to read its tables"):
        await specify.specify(sheet(LONG, "Injuries"), "", UsageTracker())
    assert model.ainvoke.await_count == 2


def test_blocks_without_header_rows_under_a_table_of_their_columns_join_it() -> None:
    rows = [["", "Area", "Injuries"], ["", "Leeds", 4], ["", "York", 5], ["South"]]
    rows += [["", "Kent", 6], ["", "Bath", 7], ["West"], ["", "Truro", 8]]
    columns = [role("B", "category", "Area"), role("C", "count", "Injuries")]
    heading = [role("A", "category", "Region"), *columns]
    total = specify.RowRole(role="total", rows=[6], column="", text="")
    lower = table("A4:C6", heading, header_rows=[], rows=[total])
    west = table("A7:C8", heading, header_rows=[])
    [found] = read(sheet(rows), table("B1:C3", columns), lower, west)
    assert found.layout.cell_range == "A1:C8"
    assert found.total_rows == {6}
    regions = [(row["region_a"], row["area_b"]) for row in observed(found).rows]
    assert regions == [(None, "Leeds"), (None, "York"), ("South", "Kent"), (None, "Bath")] + [
        ("West", "Truro")
    ]


def test_rows_each_adding_up_the_rows_below_them_to_their_level_head_groups_as_subtotals() -> None:
    rows = [["Level", "Industry", "Injuries"], ["All", "Every industry", 9]]
    rows += [["Section", "Farming", 4], ["Division", "Crops", 1], ["Division", "Fish", 3]]
    rows += [["Section", "Building", 5], ["Division", "Houses", 2], ["Division", "Roads", 3]]
    columns = [role("A", "category", "Level"), role("B", "category", "Industry")]
    columns.append(role("C", "count", "Injuries"))
    total = specify.RowRole(role="total", rows=[2], column="", text="")
    [found] = read(sheet(rows), table("A1:C8", columns, rows=[total]))
    assert found.total_rows == {2} and found.group_rows == found.subtotal_rows == {3, 6}


def test_a_division_the_rows_contradict_is_dropped_and_one_they_show_is_kept() -> None:
    rows = [["Level", "Code", "Industry", "Injuries"], ["Section", "A", "Farming", 4]]
    rows += [["Division", "01", "Crops", 1], ["Division", "02", "Fish", 3]]
    rows += [["Section", "B", "Building", 5], ["Division", "41", "Houses", 5]]
    columns = [role("A", "category", "Level"), role("B", "category", "Code", "A")]
    columns += [role("C", "category", "Industry", "B"), role("D", "count", "Injuries")]
    # The levels are proven whether or not the model already gave their rows a role.
    given = [specify.RowRole(role="subtotal", rows=[], column="A", text="Section")]
    [found] = read(sheet(rows), table("A1:D6", columns, rows=given))
    assert [c.parent for c in found.columns] == ["", "", "", ""]
    assert {r["_row"]: r["row_group"] for r in observed(found).rows}[3] == "Section A Farming"
    # The parts leave the parent column empty, and its row with their sum names their group.
    nested = [["Area", "Town", "N"], ["North", None, 9], [None, "Leeds", 4], [None, "York", 5]]
    columns = [role("A", "category", "Area"), role("B", "category", "Town", "A")]
    group = specify.RowRole(role="group", rows=[2], column="", text="")
    subtotal = specify.RowRole(role="subtotal", rows=[2], column="", text="")
    spec = table("A1:C4", [*columns, role("C", "count", "N")], rows=[group, subtotal])
    assert read(sheet(nested), spec)[0].columns[1].parent == "A"


def test_a_group_text_names_only_rows_holding_it_that_have_rows_of_their_own_below() -> None:
    rows = [["Level", "Industry", "Injuries"], ["All", "Every industry", 9]]
    rows += [["Section", "Farming", 4], ["Division", "Crops", 4], ["Section", "Mining", 0]]
    rows += [["Section", "Building", 5], ["Division", "Houses", 2], ["Division", "Roads", 3]]
    columns = [role("A", "category", "Level"), role("B", "category", "Industry")]
    columns.append(role("C", "count", "Injuries"))
    found_rows = [
        specify.RowRole(role="total", rows=[2], column="", text=""),
        specify.RowRole(role="group", rows=[], column="A", text="Section"),
        specify.RowRole(role="subtotal", rows=[], column="A", text="Section"),
    ]
    [found] = read(sheet(rows), table("A1:C8", columns, rows=found_rows))
    assert found.group_rows == {3, 6} and found.subtotal_rows == {3, 5, 6}
    heading = [["Area", "Town", "N"], ["North"], [None, "Leeds", 4], [None, "York", 5]]
    heading += [["South"], [None, "Kent", 6]]
    group = specify.RowRole(role="group", rows=[], column="A", text="North")
    columns = [role("A", "category", "Area"), role("B", "category", "Town")]
    columns.append(role("C", "count", "N"))
    [found] = read(sheet(heading), table("A1:C6", columns, rows=[group]))
    assert found.group_rows == {2}


def test_rows_beyond_the_table_are_dropped_on_the_last_attempt() -> None:
    group = specify.RowRole(role="total", rows=[2, 99], column="", text="")
    grid = {position(cell): cell for row in sheet(LONG).rows for cell in row}
    spec = specify.SheetSpec(tables=[table("A1:C7", COLUMNS, rows=[group])], left_out=[])
    with pytest.raises(ValueError, match=r"Rows \[99\] are no rows of A1:C7"):
        specify._tables(spec, sheet(LONG), grid, strict=True)
    [found] = specify._tables(spec, sheet(LONG), grid, strict=False)
    assert found.total_rows == {2}


@pytest.mark.parametrize("parent", ["", "A"])
def test_a_block_whose_heading_combines_the_other_blocks_is_proven_totals(parent: str) -> None:
    rows: list[list[object]] = [["Area", "Measure", "2020", "2021"]]
    blocks = [("All areas", (10, 12), (3, 5)), ("North", (4, 5), (1, 2)), ("South", (6, 7), (2, 3))]
    for area, pupils, schools in blocks:
        rows += [[area], [None, "Pupils", *pupils], [None, "Schools", *schools]]
        rows += [[None, "Rate", 5.0, 6.0]]
    # A measure repeated under every area crosses the areas, whatever parent the model claims.
    columns = [role("A", "category", "Area"), role("B", "category", "Measure", parent)]
    for letter, year in (("C", "2020"), ("D", "2021")):
        columns.append(role(letter, "mixed", "Value").model_copy(update={"period": year}))
    groups = specify.RowRole(role="group", rows=[2, 6, 10], column="", text="")
    spec = table("A1:D13", columns, rows=[groups])
    kinds = (("Pupils", "count"), ("Schools", "count"), ("Rate", "percent"))
    spec.measures = [Measure(text=m, type=k, unit="") for m, k in kinds]
    [found] = read(sheet(rows), spec)
    assert found.total_rows == {3, 4, 5}
