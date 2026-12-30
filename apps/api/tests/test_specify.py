"""Worksheet tables from a model's specification: the compact view, the checks and the reading."""

import asyncio
import re
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from table_specs import grid, read, role, sheet, split, table

from knowledge_assistant.clients import llm
from knowledge_assistant.clients.llm import REASKS, Refused
from knowledge_assistant.documents.spreadsheets import Sheet
from knowledge_assistant.lineage import acting
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.tables import index, specify, structure
from knowledge_assistant.tables.observations import observed
from knowledge_assistant.tables.store import card
from knowledge_assistant.tables.structure import Mark, Measure
from knowledge_assistant.tables.view import view
from knowledge_assistant.usage.tracker import UsageTracker


@pytest.fixture(autouse=True)
def run() -> Iterator[None]:
    """Each worksheet is read in one indexing run, as the tables stage reads it."""
    with acting("tables-run"):
        yield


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
    assert "rows 5-7: 3 more rows holding the same columns as row 2" in shown
    # A row holding text where the rows beside it hold numbers is shown whole for the reader.
    assert "\n9: A'Y7' B'A' C'[x]'" in shown and "'[x]'@9" in shown
    assert "rows 13-20: 8 more rows holding the same columns as row 10" in shown


def test_a_role_given_by_a_label_text_takes_every_row_reading_it_marks_and_all() -> None:
    marks = [Mark(letter="A", mark=f"[Note {n}]", note=f"note {n}") for n in (1, 2)]
    totals = structure.RowRole(role="total", level=0, rows=[], column="B", text="All industries")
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
    group = structure.RowRole(role="group", level=1, rows=[3, 6], column="A", text="")
    columns = [role("A", "category", "Area"), role("B", "count", "Injuries")]
    [found] = read(sheet(rows), table("A2:B7", columns, header_rows=[2], rows=[group]))
    groups = {row["_row"]: row["row_group"] for row in observed(found).rows}
    assert groups == {4: "North", 5: "North", 7: "South"}
    assert found.layout.title == ["Injuries by area"] and found.layout.notes == ["Source: survey"]


WIDE = [[*row, "Days" if n == 0 else n] for n, row in enumerate(LONG)]
WORDS = [COLUMNS[0], role("B", "count", "B"), COLUMNS[2]]
CODES = [["Year", "Section", "Injuries"], ["2020", "A-U", 9], ["2020", "A", 4], ["2020", "(d)", 5]]


@pytest.mark.parametrize(
    ("rows", "tables", "fault"),
    [
        (LONG, [table("A1:C7", COLUMNS), table("C5:C7", COLUMNS[2:], header_rows=[5])], "overlap"),
        (LONG, [table("A1:C4", COLUMNS)], "Numbers in C5:C7 lie outside every table"),
        (WIDE, [table("A1:D7", COLUMNS)], "Column D of A1:D7 holds numbers under"),
        (LONG, [table("A1:C7", WORDS)], "no number and no mark the answer names"),
        (CODES, [table("A1:C4", WORDS)], "Column B of A1:C4 holds no number in its data rows"),
        (LONG, [table("A1:C7", COLUMNS, header_rows=[2])], "Start the range of A1:C7 at its"),
        (LONG, [table("A1:C7", COLUMNS[:2])], "Numbers in C2:C7 lie outside every table"),
        (
            [["Area", "N"], ["Leeds"], ["York"]],
            [table("A1:B3", [role("A", "category", "Area"), role("B", "count", "N")])],
            "holds no data row",
        ),
        (
            [[None, "Area", "N"], ["North", "Leeds", 4], [None, "York", 5]],
            [table("B1:C3", [role("B", "category", "Area"), role("C", "count", "N")])],
            "A2 hold text left of B1:C3 in its rows",
        ),
    ],
)
def test_a_specification_that_breaks_the_worksheet_is_refused_with_its_fault(
    rows: list, tables: list, fault: str
) -> None:
    with pytest.raises(ValueError, match=fault):
        read(sheet(rows), *tables)


def test_a_heading_left_of_a_range_in_a_row_without_values_starts_the_range() -> None:
    rows = [[None, "Area", "N"], ["North"], [None, "Leeds", 4], [None, "York", 5]]
    columns = [role("B", "category", "Area"), role("C", "count", "N")]
    [found] = read(sheet(rows), table("B1:C4", columns))
    assert found.layout.headings == {2: {"A": "North"}}
    groups = {row["_row"]: row["row_group"] for row in observed(found).rows}
    assert groups == {3: "North", 4: "North"}
    total = structure.RowRole(role="total", level=0, rows=[9], column="", text="")
    with pytest.raises(ValueError, match="B1:C4 starts at column A, where headings over its rows"):
        read(sheet(rows), table("B1:C4", columns, rows=[total]))


def test_numbers_left_out_with_a_reason_stay_outside_every_table() -> None:
    left = [structure.LeftOut(cell_range="C5:C7", reason="a second block")]
    [found] = read(sheet(LONG), table("A1:C4", COLUMNS), left=left)
    assert sorted(found.layout.rows) == [2, 3, 4]


def test_a_group_followed_by_another_group_and_columns_differing_in_more_than_period() -> None:
    rows = [["Area", "Pupils / Number", "Pupils / Percent"], ["North"], ["South"], ["Kent", 6, 50]]
    groups = structure.RowRole(role="group", level=1, rows=[2, 3], column="", text="")
    columns = [role("A", "category", "Area"), role("B", "count", "Pupils")]
    columns.append(role("C", "percent", "Pupils"))
    with pytest.raises(ValueError, match="Group rows 2 are followed by no row of their own group"):
        read(sheet(rows), table("A1:C4", columns, rows=[groups]))
    single = structure.RowRole(role="group", level=1, rows=[3], column="", text="")
    [found] = read(sheet(rows), table("A1:C4", columns, rows=[single]))
    assert [c.label for c in found.columns[1:]] == ["Pupils, Number", "Pupils, Percent"]


def test_a_table_without_value_columns_stays_worksheet_text() -> None:
    rows = [["Code", "Meaning"], ["[x]", "Not available"], ["[z]", "Not applicable"]]
    rows += [[None], ["Area", "N"], ["Leeds", 4], ["York", 5]]
    codes = table("A1:B3", [role("A", "category", "Code"), role("B", "text", "Meaning")])
    areas = table(
        "A5:B7", [role("A", "category", "Area"), role("B", "count", "N")], header_rows=[5]
    )
    [found] = read(sheet(rows), codes, areas)
    assert found.layout.cell_range == "A5:B7"


def test_a_heading_over_rows_of_its_own_that_no_row_carries_is_refused() -> None:
    rows = [[None, "Item", "N"], ["SECTION"], [None, "Total", 9], ["Share of:"]]
    rows += [[None, "Boys", 4], [None, "Girls", 5]]
    columns = [role("B", "category", "Item"), role("C", "count", "N")]
    total = structure.RowRole(role="total", level=0, rows=[3], column="", text="")
    inner = structure.RowRole(role="group", level=1, rows=[4], column="", text="")
    with pytest.raises(ValueError, match="Headings A2 'SECTION' name no row of"):
        read(sheet(rows), table("A1:C6", columns, rows=[total, inner]))
    outer = structure.RowRole(role="group", level=1, rows=[2], column="", text="")
    inside = inner.model_copy(update={"level": 2})
    [found] = read(sheet(rows), table("A1:C6", columns, rows=[total, outer, inside]))
    groups = {row["_row"]: row["row_group"] for row in observed(found).rows}
    assert groups == {3: None, 5: "SECTION · Share of:", 6: "SECTION · Share of:"}


def test_a_role_text_named_for_the_wrong_column_reads_the_one_column_holding_it() -> None:
    rows = [[None, None, "N"], ["Share of:"], [None, "Boys", 4], [None, "Girls", 5]]
    rows += [[None, "Rate of:"], [None, "Boys", 1], [None, "Girls", 2]]
    columns = [role("B", "category", "Item"), role("C", "count", "N")]
    share = structure.RowRole(role="group", level=1, rows=[], column="B", text="Share of:")
    rate = structure.RowRole(role="group", level=1, rows=[], column="A", text="Rate of:")
    [found] = read(sheet(rows), table("A1:C7", columns, rows=[share, rate]))
    assert found.group_rows == {2: 1, 5: 1}
    rows[4][0] = "Rate of:"
    either = rate.model_copy(update={"column": "C"})
    with pytest.raises(ValueError, match="No row of C reads 'Rate of:'"):
        read(sheet(rows), table("A1:C7", columns, rows=[share, either]))


def test_a_mark_named_for_two_columns_whose_texts_one_ends_is_cut_once() -> None:
    rows = [[None, "Item", "N"], ["Share of (1):"], [None, "Boys", 4], [None, "Girls", 5]]
    columns = [role("B", "category", "Item"), role("C", "count", "N")]
    marks = [Mark(letter=x, mark="(1):", note="Of all sessions.") for x in ("A", "B")]
    [found] = read(sheet(rows), table("A1:C4", columns, marks=marks))
    groups = {row["_row"]: row["row_group"] for row in observed(found).rows}
    assert groups == {3: "Share of", 4: "Share of"}


def test_rows_that_code_proves_are_sums_of_the_others_take_the_total_role() -> None:
    [found] = read(sheet(LONG), table("A1:C7", COLUMNS))
    assert found.total_rows == {2, 5}


async def test_a_sheet_without_numbers_makes_no_call_and_a_refused_spec_is_asked_to_its_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad = structure.SheetSpec(tables=[table("A1:C4", COLUMNS)], left_out=[])
    calls = AsyncMock(return_value=bad)
    model = SimpleNamespace(ainvoke=calls)
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _, **k: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    assert await specify.specify(sheet([["Notes"], ["Read me"]]), "", UsageTracker()) == ([], None)
    assert calls.await_count == 0
    with pytest.raises(Refused, match="lie outside every table"):
        await specify.specify(sheet(LONG), "", UsageTracker())
    assert calls.await_count == 1 + REASKS


async def test_a_retry_reads_a_worksheet_from_the_specification_its_checks_accepted(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    good = structure.SheetSpec(tables=[table("A1:C7", COLUMNS)], left_out=[])
    bad = structure.SheetSpec(tables=[table("A1:C4", COLUMNS)], left_out=[])
    model = SimpleNamespace(ainvoke=AsyncMock(side_effect=[good, good]))
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _, **k: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    kept = lineage_records["answers"].rows

    async def rows() -> list[int]:
        [found], answer = await specify.specify(sheet(LONG), "", UsageTracker())
        assert answer in kept
        return sorted(found.layout.rows)

    assert await rows() == await rows() == [2, 3, 4, 5, 6, 7]
    [held] = kept.values()
    assert model.ainvoke.await_count == 1 and held["answer"] == good.model_dump(mode="json")
    # A kept answer that today's checks refuse stays where it is, and the worksheet is asked afresh.
    held["answer"] = bad.model_dump(mode="json")
    assert await rows() == [2, 3, 4, 5, 6, 7]
    assert model.ainvoke.await_count == 2 and len(kept) == 2


async def test_a_worksheet_that_fails_lets_those_in_progress_finish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    finished: list[str] = []

    async def read_sheet(found: Sheet, *_: object) -> list:
        if found.name == "Broken":
            await asyncio.sleep(0)
            raise RuntimeError("The model is away.")
        await asyncio.sleep(0.01)
        finished.append(found.name)
        return [], None

    monkeypatch.setattr(index, "specify", read_sheet)
    sheets = [sheet(LONG, name) for name in ("Broken", "Leeds", "York")]
    with pytest.raises(RuntimeError, match="The model is away"):
        await index.worksheet_tables(sheets, UsageTracker(), AsyncMock())
    assert finished == ["Leeds", "York"]


async def test_a_worksheet_no_answer_specifies_or_too_large_to_view_fails_with_its_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = structure.SheetSpec(tables=[table("A1:C7", WORDS)], left_out=[])
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=broken))
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _, **k: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    with pytest.raises(Refused) as refused:
        await specify.specify(sheet(LONG, "Injuries"), "", UsageTracker())
    # The admin reads which worksheet, and the log keeps what the checks found.
    assert refused.value.reason == "The model couldn't read the tables of worksheet Injuries."
    assert "Column B of A1:C7 holds no number" in str(refused.value)
    monkeypatch.setattr(specify, "MAX_VIEW_CHARS", 100)
    with pytest.raises(ApiError, match="Worksheet Injuries is too large to read its tables"):
        await specify.specify(sheet(LONG, "Injuries"), "", UsageTracker())
    # A sheet too large to view is never asked.
    assert model.ainvoke.await_count == 1 + REASKS


def test_blocks_without_header_rows_under_a_table_of_their_columns_join_it() -> None:
    rows = [["", "Area", "Injuries"], ["", "Leeds", 4], ["", "York", 5], ["South"]]
    rows += [["", "Kent", 6], ["", "Bath", 7], ["West"], ["", "Truro", 8]]
    columns = [role("B", "category", "Area"), role("C", "count", "Injuries")]
    heading = [role("A", "category", "Region"), *columns]
    total = structure.RowRole(role="total", level=0, rows=[6], column="", text="")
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
    total = structure.RowRole(role="total", level=0, rows=[2], column="", text="")
    [found] = read(sheet(rows), table("A1:C8", columns, rows=[total]))
    assert (
        found.total_rows == {2}
        and found.group_rows == {3: 1, 6: 1}
        and found.subtotal_rows == {3, 6}
    )


def test_a_division_the_rows_contradict_is_dropped_and_one_they_show_is_kept() -> None:
    rows = [["Level", "Code", "Industry", "Injuries"], ["Section", "A", "Farming", 4]]
    rows += [["Division", "01", "Crops", 1], ["Division", "02", "Fish", 3]]
    rows += [["Section", "B", "Building", 5], ["Division", "41", "Houses", 5]]
    columns = [role("A", "category", "Level"), role("B", "category", "Code", "A")]
    columns += [role("C", "category", "Industry", "B"), role("D", "count", "Injuries")]
    # The levels are proven whether or not the model already gave their rows a role.
    given = [structure.RowRole(role="subtotal", level=0, rows=[], column="A", text="Section")]
    [found] = read(sheet(rows), table("A1:D6", columns, rows=given))
    assert [c.parent for c in found.columns] == ["", "", "", ""]
    assert {r["_row"]: r["row_group"] for r in observed(found).rows}[3] == "Section A Farming"
    # The parts leave the parent column empty, and its row with their sum names their group.
    nested = [["Area", "Town", "N"], ["North", None, 9], [None, "Leeds", 4], [None, "York", 5]]
    columns = [role("A", "category", "Area"), role("B", "category", "Town", "A")]
    group = structure.RowRole(role="group", level=1, rows=[2], column="", text="")
    subtotal = structure.RowRole(role="subtotal", level=0, rows=[2], column="", text="")
    spec = table("A1:C4", [*columns, role("C", "count", "N")], rows=[group, subtotal])
    assert read(sheet(nested), spec)[0].columns[1].parent == "A"


def test_a_level_row_without_rows_of_its_own_ends_the_group_before_it() -> None:
    rows = [["Level", "Industry", "Injuries"], ["All", "Every industry", 9]]
    rows += [["Section", "Farming", 4], ["Division", "Crops", 4], ["Section", "Mining", 0]]
    rows += [["Section", "Building", 5], ["Division", "Houses", 2], ["Division", "Roads", 3]]
    columns = [role("A", "category", "Level"), role("B", "category", "Industry")]
    columns.append(role("C", "count", "Injuries"))
    found_rows = [
        structure.RowRole(role="total", level=0, rows=[2], column="", text=""),
        structure.RowRole(role="group", level=1, rows=[], column="A", text="Section"),
        structure.RowRole(role="subtotal", level=0, rows=[], column="A", text="Section"),
    ]
    [found] = read(sheet(rows), table("A1:C8", columns, rows=found_rows))
    assert found.group_rows == {3: 1, 5: 1, 6: 1} and found.subtotal_rows == {3, 5, 6}


def test_a_group_text_names_only_the_headings_reading_it() -> None:
    heading = [["Area", "Town", "N"], ["North"], [None, "Leeds", 4], [None, "York", 5]]
    heading += [["South"], [None, "Kent", 6]]
    group = structure.RowRole(role="group", level=1, rows=[], column="A", text="North")
    columns = [role("A", "category", "Area"), role("B", "category", "Town")]
    columns.append(role("C", "count", "N"))
    [found] = read(sheet(heading), table("A1:C6", columns, rows=[group]))
    assert found.group_rows == {2: 1}


def test_rows_beyond_the_table_are_refused() -> None:
    group = structure.RowRole(role="total", level=0, rows=[2, 99], column="", text="")
    with pytest.raises(ValueError, match=r"Rows \[99\] are no rows of A1:C7"):
        read(sheet(LONG), table("A1:C7", COLUMNS, rows=[group]))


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
    groups = structure.RowRole(role="group", level=1, rows=[2, 6, 10], column="", text="")
    spec = table("A1:D13", columns, rows=[groups])
    kinds = (("Pupils", "count"), ("Schools", "count"), ("Rate", "percent"))
    spec.measures = [Measure(text=m, type=k, unit="") for m, k in kinds]
    [found] = read(sheet(rows), spec)
    assert found.total_rows == {3, 4, 5}


def test_headings_in_a_column_no_data_row_fills_name_their_rows_and_end_inner_headings() -> None:
    rows = [[None, "Item", "N"], ["Counts"], [None, "Pupils", 5], [None, "Rate of:"]]
    rows += [[None, "Illness", 3], ["Shares (2)"], [None, "Illness", 2]]
    columns = [role("B", "category", "Item"), role("C", "count", "N")]
    sections = structure.RowRole(role="group", level=1, rows=[2, 6], column="", text="")
    rounded = [Mark(letter="A", mark="(2)", note="Rounded.")]
    [found] = read(sheet(rows), table("A1:C7", columns, rows=[sections], marks=rounded))
    groups = {row["_row"]: row["row_group"] for row in observed(found).rows}
    assert groups == {3: "Counts", 5: "Counts · Rate of:", 7: "Shares"}
    assert found.marks == {"Shares (2)": ("Shares", "Rounded.")}


def test_columns_their_headers_tell_apart_share_no_label_for_one_period() -> None:
    rows = [[None, "Primary", "Secondary", "Primary"], ["Area", "2019", "2019", "2020"]]
    rows.append(["Leeds", 4, 5, 6])
    columns = [role("A", "category", "Area"), role("B", "count", "Pupils", period="2019")]
    columns.append(role("C", "count", "Pupils", period="2019"))
    columns.append(role("D", "count", "Pupils", period="2020"))
    [found] = read(sheet(rows), table("A1:D3", columns, header_rows=[1, 2]))
    labels = [c.label for c in found.columns[1:]]
    assert labels == ["Pupils, Primary", "Pupils, Secondary", "Pupils, Primary"]


def test_header_parts_naming_their_period_tell_columns_apart_without_it() -> None:
    rows = [[None, "Primary", "Secondary", "All"]]
    rows.append(["Area", "Pupils in 2019 (1)", "Pupils in 2019 (1)", "Pupils in 2018 (1)"])
    rows.append(["Leeds", 4, 5, 9])
    columns = [role("A", "category", "Area"), role("B", "count", "Pupils", period="2019")]
    columns.append(role("C", "count", "Pupils", period="2019"))
    columns.append(role("D", "count", "Pupils", period="2018"))
    [found] = read(sheet(rows), table("A1:D3", columns, header_rows=[1, 2]))
    labels = [c.label for c in found.columns[1:]]
    assert labels == ["Pupils, Primary", "Pupils, Secondary", "Pupils, All"]


def test_a_group_inside_another_names_its_rows_by_both_and_ends_at_an_outer_group() -> None:
    rows = [["Item", "N"], ["Pupils with absence of:"], ["Overall", 9], ["Illness", 4]]
    rows += [["Other", 5], ["Pupils without absence"], ["Boys", 3]]
    columns = [role("A", "category", "Item"), role("B", "count", "N")]
    outer = structure.RowRole(role="group", level=1, rows=[2, 6], column="", text="")
    inner = structure.RowRole(role="group", level=2, rows=[3], column="", text="")
    [found] = read(sheet(rows), table("A1:B7", columns, rows=[outer, inner]))
    groups = {row["_row"]: row["row_group"] for row in observed(found).rows}
    within = "Pupils with absence of: · Overall"
    assert groups == {
        3: within,
        4: within,
        5: within,
        7: "Pupils without absence",
    }
    assert found.group_rows == {2: 1, 3: 2, 6: 1}


def test_numbers_in_a_column_no_header_names_can_be_left_out_of_the_table_around_them() -> None:
    rows = [["Area", "N", None, "M"], ["Leeds", 4, 0, 5], ["York", 5, 0, 6]]
    columns = [role("A", "category", "Area"), role("B", "count", "N"), role("D", "count", "M")]
    spacer = structure.LeftOut(cell_range="C2:C3", reason="No header names these zeros.")
    [found] = read(sheet(rows), table("A1:D3", columns), left=[spacer])
    assert [c.letter for c in found.columns] == ["A", "B", "D"]
    with pytest.raises(ValueError, match="C2 of A1:D3 holds a number in no listed column"):
        read(sheet(rows), table("A1:D3", columns))


def test_numbers_under_a_header_merged_over_their_column_are_never_left_out() -> None:
    rows = [["Area", "Code", None, "N"], ["Leeds", "E08", 35, 4], ["York", "E06", 14, 5]]
    worksheet = sheet(rows)
    worksheet.merged = ["B1:C1"]
    columns = [role("A", "category", "Area"), role("B", "category", "Code")]
    columns.append(role("D", "count", "N"))
    numbers = structure.LeftOut(cell_range="C2:C3", reason="No header names these numbers.")
    with pytest.raises(ValueError, match="Column C of A1:D3 holds numbers under the header 'Code'"):
        read(worksheet, table("A1:D3", columns), left=[numbers])


def test_a_block_naming_header_rows_above_it_starts_at_them() -> None:
    [found] = read(sheet(LONG), table("A2:C7", COLUMNS, header_rows=[1]))
    assert found.layout.cell_range == "A1:C7" and sorted(found.layout.rows) == [2, 3, 4, 5, 6, 7]


def test_a_fault_of_joined_blocks_names_the_join_it_is_read_by() -> None:
    rows = [["Area", "Injuries"], ["Leeds", 4], ["York", 5], [], ["Kent", 6], ["Bath", 7]]
    columns = [role("A", "category", "Area"), role("B", "count", "Injuries")]
    beyond = structure.RowRole(role="total", level=0, rows=[99], column="", text="")
    lower = table("A5:B6", columns, header_rows=[], rows=[beyond])
    joined = r"A5:B6 reads its columns from the header of A1:B3, so the two are one table, A1:B6\."
    with pytest.raises(ValueError, match=joined + r" Rows \[99\] are no rows of A1:B6"):
        read(sheet(rows), table("A1:B3", columns), lower)


KINDS = [["Item", "2019", "2020"], ["Pupils", 10, 12], ["Schools", 3, 4], [], ["Illness", 2.5, 3.5]]
KINDS.append(["Other", 1.5, 1.0])


def kind_columns(kind: str) -> list[structure.ColumnRole]:
    values = [role(x, kind, "Value", period=y) for x, y in (("B", "2019"), ("C", "2020"))]
    return [role("A", "category", "Item"), *values]


def units(found: list) -> dict[int, str]:
    return {row["_row"]: row["row_unit"] for row in observed(found[0]).rows}


def test_a_block_typed_apart_from_a_mixed_table_gives_its_rows_their_kind() -> None:
    measures = [Measure(text=t, type="count", unit="") for t in ("Pupils", "Schools")]
    upper = table("A1:C3", kind_columns("mixed"), measures=measures)
    found = read(sheet(KINDS), upper, table("A5:C6", kind_columns("percent"), header_rows=[]))
    assert [c.type for c in found[0].columns[1:]] == ["mixed", "mixed"]
    assert units(found) == {2: "count", 3: "count", 5: "percent", 6: "percent"}


def test_blocks_typed_apart_turn_their_columns_mixed_with_each_blocks_kind() -> None:
    upper = table("A1:C3", kind_columns("count"))
    found = read(sheet(KINDS), upper, table("A5:C6", kind_columns("percent"), header_rows=[]))
    assert found[0].layout.cell_range == "A1:C6"
    assert units(found) == {2: "count", 3: "count", 5: "percent", 6: "percent"}


def test_a_block_whose_shared_columns_hold_several_kinds_is_refused() -> None:
    lower = [role("A", "category", "Item"), role("B", "percent", "Share", period="2019")]
    lower.append(role("C", "amount", "Cost", period="2020"))
    with pytest.raises(ValueError, match="A5:C6 types the columns B, C as several kinds"):
        read(
            sheet(KINDS),
            table("A1:C3", kind_columns("count")),
            table("A5:C6", lower, header_rows=[]),
        )


def test_a_mixed_row_counted_by_its_measure_holds_a_whole_number() -> None:
    rows = [["Item", "2019", "2020"], ["Pupils", 10.5, 12], ["Share", 4.5, 5.5]]
    measures = [
        Measure(text="Pupils", type="count", unit=""),
        Measure(text="Share", type="percent", unit=""),
    ]
    with pytest.raises(
        ValueError, match="Rows 2 are counts by their measure or block but hold fractions"
    ):
        read(sheet(rows), table("A1:C3", kind_columns("mixed"), measures=measures))


PERIODS = [["Industry [Note 5]", "2024/25r\n[Note 1]", "2025/26p\n[Note 1] [Note 2]"]]
PERIODS += [["Farming", 3, 4], ["Mining", 5, 6]]


def dated(last: str, marks: list[tuple[str, str, str]]) -> structure.TableSpec:
    columns = [role("A", "category", "Industry")]
    columns += [role("B", "count", "Deaths", period="2024/25")]
    columns += [role("C", "count", "Deaths", period=last)]
    given = [Mark(letter=letter, mark=mark, note=note) for letter, mark, note in marks]
    return table("A1:C3", columns, marks=given)


@pytest.mark.parametrize("last", ["2025/26", "2025/26p"])
def test_the_marks_on_a_headers_period_are_cut_from_it_and_told(last: str) -> None:
    marks = [("B", "r", "Final."), ("C", "p", "Early."), ("C", "[Note 2]", "Early.")]
    marks += [("B", "[Note 1]", "2024/25 is final."), ("C", "[Note 1]", "2025/26 is not.")]
    [found] = read(sheet(PERIODS), dated(last, marks))
    # The marks tell no measures apart, so each row holds one measure over both periods.
    assert {row["period"] for row in observed(found).rows} == {"2024/25", "2025/26"}
    said = {mark["plain"]: mark["note"] for mark in card(0, found)["marks"]}
    assert said == {"2024/25": "Final.; 2024/25 is final.", "2025/26": "Early.; 2025/26 is not."}


def test_a_mark_named_for_one_column_ends_the_periods_of_the_others() -> None:
    marks = [("C", mark, mark) for mark in ("r", "p", "[Note 1]", "[Note 2]")]
    [found] = read(sheet(PERIODS), dated("2025/26", marks))
    assert found.marks["2024/25r\n[Note 1]"] == ("2024/25", "r; [Note 1]")


def test_a_number_as_a_mark_never_takes_a_digit_of_a_period() -> None:
    rows = [["Industry", "2024/25", "2025/265", "2026/275"], ["Farming", 3, 4, 5]]
    years = [("B", "2024/25"), ("C", "2025/26"), ("D", "2026/275")]
    columns = [role("A", "category", "Industry")]
    columns += [role(letter, "count", "Deaths", period=year) for letter, year in years]
    marks = [Mark(letter=letter, mark="5", note="Estimated.") for letter in "CD"]
    [found] = read(sheet(rows), table("A1:D2", columns, marks=marks))
    assert [c.period for c in found.columns[1:]] == ["2024/25", "2025/26", "2026/27"]


def test_a_header_going_on_after_its_period_without_a_mark_is_sent_back() -> None:
    marks = [("B", mark, mark) for mark in ("r", "[Note 1]", "[Note 2]")]
    with pytest.raises(ValueError, match=r"column C goes on after its period 2025/26 to 2025/26p"):
        read(sheet(PERIODS), dated("2025/26", marks))
    [found] = read(sheet(PERIODS), dated("2025/26p", marks))
    assert found.columns[2].period == "2025/26p"


def test_a_mark_after_other_words_of_a_header_is_not_its_periods() -> None:
    rows = [["School", "Enrolments in 2019 (1)"], ["North", 3], ["South", 5]]
    columns = [role("A", "category", "School"), role("B", "count", "Enrolments", period="2019")]
    marks = [Mark(letter="B", mark="(1)", note="Aged 5 to 15.")]
    [found] = read(sheet(rows), table("A1:B3", columns, marks=marks))
    assert (found.columns[1].period, found.marks) == ("2019", {})


def test_the_numbers_of_a_list_kept_as_text_lie_in_no_table() -> None:
    rows = [["List of tables"], [1, "Claims by industry"], [2, "Claims by age"]]
    columns = [role("A", "category", "Table"), role("B", "text", "Title")]
    assert read(sheet(rows), table("A2:B3", columns, header_rows=[])) == []


def test_a_mark_is_cut_from_a_word_inside_a_heading() -> None:
    rows = [["Item", "Claims"], ["Region(8) where injury occurred"], ["North", 4], ["South", 5]]
    columns = [role("A", "category", "Item"), role("B", "count", "Claims")]
    group = structure.RowRole(role="group", level=1, rows=[2], column="", text="")
    mark = structure.Mark(letter="A", mark="(8)", note="Regions group areas.")
    [found] = read(sheet(rows), table("A1:B4", columns, rows=[group], marks=[mark]))
    assert {row["row_group"] for row in observed(found).rows} == {"Region where injury occurred"}
    assert found.marks["Region(8) where injury occurred"][1] == "Regions group areas."


def test_a_marked_heading_names_its_group_without_the_mark_and_keeps_its_measure() -> None:
    rows = [["Item", "Value"], ["Rate [r]"], ["North", 4.5], ["Deaths"], ["South", 5]]
    columns = [role("A", "category", "Item"), role("B", "mixed", "Value")]
    group = structure.RowRole(role="group", level=1, rows=[2, 4], column="", text="")
    given = {"Rate [r]": "measure", "Deaths": "count"}
    measures = [structure.Measure(text=text, type=kind, unit="") for text, kind in given.items()]
    mark = structure.Mark(letter="A", mark="[r]", note="Revised.")
    fields = {"rows": [group], "measures": measures, "marks": [mark]}
    [found] = read(sheet(rows), table("A1:B5", columns, **fields))
    named = [(row["row_group"], row["row_unit"]) for row in observed(found).rows]
    assert named == [("Rate", "measure"), ("Deaths", "count")]


DATED = [["Region", "2020", "2021 (P)"], ["North", 4, 5], ["South", 6, 7]]


def _dated(*marks: structure.Mark, label: str = "Claims") -> structure.Table:
    columns = [role("A", "category", "Region"), role("B", "count", "Claims", period="2020")]
    columns.append(role("C", "count", label, period="2021"))
    [found] = read(sheet(DATED), table("A1:C3", columns, marks=list(marks)))
    return found


def test_a_mark_the_notes_name_without_its_brackets_leaves_the_year_to_its_measure() -> None:
    found = _dated(structure.Mark(letter="C", mark="P", note="provisional"))
    assert [(row["period"], row["claims"]) for row in observed(found).rows][:2] == [
        ("2020", 4.0),
        ("2021", 5.0),
    ]
    assert found.marks == {"2021 (P)": ("2021", "provisional")}


def test_an_ending_no_mark_explains_sends_a_lone_year_back_unless_its_measure_is_named_apart() -> (
    None
):
    with pytest.raises(ValueError, match=r"after its period with \(P\) in C"):
        _dated()
    assert [c.label for c in _dated(label="Expected claims").columns[1:]] == [
        "Claims",
        "Expected claims",
    ]


def test_a_note_keeps_the_sign_it_explains_and_no_number_beside_it() -> None:
    rows = [["Area", "N"], ["Leeds", 4], ["Symbols:"], ["..", "not available"], ["P", "early", 7]]
    columns = [role("A", "category", "Area"), role("B", "count", "N")]
    left = structure.LeftOut(cell_range="C5:C5", reason="")
    spec = structure.SheetSpec(tables=[table("A1:B2", columns)], left_out=[left])
    [found] = specify._tables(spec, sheet(rows), grid(sheet(rows)))
    assert found.layout.notes == ["Symbols:", ".. | not available", "P | early"]


def test_one_refusal_names_the_faults_of_every_kind_and_table() -> None:
    rows = [["Area", "Claims"], ["Leeds", 4.5], ["York", 5.1], [], ["Age", "Deaths"], ["Old", 1.5]]
    columns = [role("A", "category", "Area"), role("B", "count", "Claims")]
    mark = structure.Mark(letter="A", mark="(9)", note="")
    tables = [table("A1:B3", columns, marks=[mark]), table("A5:B6", columns, header_rows=[5])]
    with pytest.raises(ValueError, match=r"\(9\) in A.*B in rows 2, 3 hold.*B in rows 6 hold"):
        read(sheet(rows), *tables)


def test_a_path_names_its_groups_in_sheet_order_and_ends_where_their_column_goes_on() -> None:
    assert {row["_row"]: row["row_group"] for row in observed(split()).rows} == {
        2: None,
        4: "Industry · Farming",
        5: "Industry · Farming",
        6: "Industry · Farming",
        7: "Industry",
        10: "Injury · Gradual onset",
        11: "Injury",
    }


def test_no_length_limit_cuts_what_the_model_writes_for_people() -> None:
    # A limited string is ended at its limit while it is written, so it stops in mid-sentence.
    defined = structure.SheetSpec.model_json_schema()["$defs"]
    limited = {
        name
        for model in defined.values()
        for name, schema in model["properties"].items()
        if "maxLength" in schema
    }
    assert limited == {"mark", "text"}


def test_a_shared_note_names_its_rows_in_the_sheets_order() -> None:
    regions = ["London", "Leeds", "York", "Hull", "Bath", "Derby", "Truro", "Kent", "Essex"]
    cells = [["Region", "Deaths"], *([f"{name} (5)", 4] for name in regions), ["(5) Rounded."]]
    columns = [role("A", "category", "Region"), role("B", "count", "Deaths")]
    marks = [Mark(letter="A", mark="(5)", note="Rounded.")]
    [found] = read(sheet(cells), table("A1:B10", columns, marks=marks))
    assert [mark["plain"] for mark in card(0, found)["marks"]] == regions
    named = ", ".join(f'"{name}"' for name in regions)
    context = index.search_inputs(0, found).notes
    assert context.endswith(f"<p>Note on {named}: (5) Rounded.</p>")


def test_a_marks_meaning_reaches_the_card_whole() -> None:
    meaning = ("Affected by the pandemic. " * 30).strip()
    marks = [Mark(letter="A", mark="[Note 1]", note=meaning)]
    cells = sheet([["Year", "Deaths"], ["2020 [Note 1]", 4]])
    columns = [role("A", "period", "Year"), role("B", "count", "Deaths")]
    [found] = read(cells, table("A1:B2", columns, marks=marks))
    assert card(0, found)["marks"][0]["note"] == meaning


def test_a_sign_in_place_of_a_value_keeps_its_meaning_and_its_cells_stay_empty() -> None:
    marks = [
        Mark(letter="B", mark="[k]", note="Less than 1%"),
        Mark(letter="B", mark="[z]", note=""),
    ]
    cells = sheet([["Industry", "Share"], ["Farming", 4], ["Mining", "[k]"], ["Fishing", 2]])
    columns = [role("A", "category", "Industry"), role("B", "percent", "Share")]
    [found] = read(cells, table("A1:B4", columns, marks=marks))
    # A named sign that no value cell holds says nothing of the table, so it is left out.
    assert card(0, found)["marks"] == [{"text": "[k]", "plain": "[k]", "note": "Less than 1%"}]
    assert [row["share_b"] for row in structure.records(found)] == [4, None, 2]
    # A sign named for a label column is read as the sign it is, not refused as a mark.
    misnamed = [Mark(letter="A", mark="[k]", note="Less than 1%")]
    [same] = read(cells, table("A1:B4", columns, marks=misnamed))
    assert same.marks == found.marks


async def test_production_corrects_a_refused_reading_with_its_faults_and_its_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm.settings, "app_env", "production")
    good = structure.SheetSpec(tables=[table("A1:C7", COLUMNS)], left_out=[])
    bad = structure.SheetSpec(tables=[table("A1:C4", COLUMNS)], left_out=[])
    model = SimpleNamespace(ainvoke=AsyncMock(side_effect=[bad, good]))
    monkeypatch.setattr(
        specify,
        "chat_model",
        lambda _, **k: SimpleNamespace(with_structured_output=lambda *a, **k: model),
    )
    tracker = UsageTracker()
    [found], _ = await specify.specify(sheet(LONG), "", tracker)
    assert sorted(found.layout.rows) == [2, 3, 4, 5, 6, 7]
    asked = model.ainvoke.await_args.args[0]
    assert asked[-2] == ("ai", bad.model_dump_json())
    assert "lie outside every table" in asked[-1][1]
    assert tracker.refused == ["The model couldn't read the tables of worksheet Sheet."]


@pytest.mark.parametrize("sign", ["NA", "Nil", "[low]", "[x]", ".."])
def test_a_value_cell_writing_no_number_stands_for_a_value_as_the_marks_name_it(sign: str) -> None:
    rows = [["Area", "Injuries"], ["Leeds", 4], ["York", sign], ["Hull", 7]]
    columns = [role("A", "category", "Area"), role("B", "count", "Injuries")]
    # Whatever the cell prints, only the reader names what stands in for a value.
    with pytest.raises(ValueError, match=rf"B3 holds '{re.escape(sign)}' in a value column"):
        read(sheet(rows), table("A1:B4", columns))
    named = [Mark(letter="B", mark=sign, note="Not available.")]
    [found] = read(sheet(rows), table("A1:B4", columns, marks=named))
    values = [row["injuries_b"] for row in observed(found).rows]
    assert values == [4, None, 7] and found.marks[sign] == (sign, "Not available.")
