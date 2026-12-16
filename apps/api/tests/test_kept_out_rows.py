"""What a query is told when it leaves rows out of its result or counts one thing twice."""

import json
from unittest.mock import AsyncMock

import pytest
from table_specs import read, role, sheet, split, table

from knowledge_assistant.tables import queries, query_labels
from knowledge_assistant.tables.observations import exceeds
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.tables.structure import RowRole, Table

ROWS = [["Industry", "Year", "Deaths"], ["All", "2025", 9], ["Farming", "2025", 2]]
ROWS += [["Mining", "2025", 7], ["Farming", "2024", 3]]
EVERY = "No row meets every condition."


def _session(monkeypatch: pytest.MonkeyPatch, found: Table) -> queries.TableSession:
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([found])))
    return queries.TableSession({"a1": ({"_id": "d", "filename": "a.xlsx"}, card(0, found))})


async def _note(session: queries.TableSession, select: str) -> str:
    reply = json.loads(await session.run_sql({"sql": f"SELECT {select}"}, {}, []))
    await session.close()
    return reply.get("note", "")


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> queries.TableSession:
    columns = [role("A", "category", "Industry"), role("B", "period", "Year")]
    columns += [role("C", "count", "Deaths")]
    total = RowRole(role="total", level=0, rows=[2], column="", text="")
    [found] = read(sheet(ROWS), table("A1:C5", columns, rows=[total]))
    return _session(monkeypatch, found)


@pytest.mark.parametrize(
    ("select", "told"),
    [
        (
            "deaths_c FROM a1 WHERE industry_a = 'All' AND row_kind = 'data'",
            f"{EVERY} Rows exist without (industry_a = 'All'), or without (row_kind = 'data').",
        ),
        # A sum over no row is empty and a count of none is 0, which read like figures.
        (
            "sum(deaths_c) FROM a1 WHERE year_b = '2024' AND row_kind = 'total'",
            f"{EVERY} Rows exist without (year_b = '2024'), or without (row_kind = 'total').",
        ),
        ("count(*) AS n FROM a1 WHERE industry_a = 'Fishing'", EVERY),
        # Leaving out either of two conditions that no row meets still finds none.
        ("deaths_c FROM a1 WHERE industry_a = 'Fishing' AND deaths_c > 99", EVERY),
        ("deaths_c FROM a1 WHERE NOT (_row > 0)", EVERY),
        # These results are empty though rows meet the conditions.
        ("deaths_c FROM a1 WHERE industry_a = 'Farming' LIMIT 5 OFFSET 9", ""),
        ("industry_a FROM a1 WHERE _row > 2 GROUP BY industry_a HAVING sum(deaths_c) > 99", ""),
        ("deaths_c FROM a1 WHERE industry_a = 'Farming' AND year_b = '2025'", ""),
        # A condition on a name that only the SELECT gives still answers.
        ("deaths_c * 2 AS twice FROM a1 WHERE twice > 99 AND industry_a = 'Mining'", ""),
    ],
)
async def test_a_query_whose_conditions_no_row_meets_names_those_in_the_way(
    session: queries.TableSession, select: str, told: str
) -> None:
    note = await _note(session, select)
    assert note.startswith(told) if told else EVERY not in note
    assert ("Rows exist" in note) == ("Rows exist" in told)
    assert "leaves out" not in note


async def test_a_label_with_spaces_around_it_on_the_sheet_is_matched_without_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    columns = [role("A", "category", "Age"), role("B", "count", "Claims")]
    [found] = read(sheet([["Age", "Claims"], ["55-64 ", 37]]), table("A1:B2", columns))
    session = _session(monkeypatch, found)
    reply = json.loads(
        await session.run_sql({"sql": "SELECT claims_b FROM a1 WHERE age_a = '55-64'"}, {}, [])
    )
    await session.close()
    assert reply["rows"][0][0] == "37" and "note" not in reply


@pytest.mark.parametrize(
    ("ending", "told"),
    [("LIMIT 2", True), ("LIMIT 9", False), ("LIMIT 9 OFFSET 1", True), ("LIMIT 50%", True)],
)
async def test_only_a_result_its_limit_fills_is_said_to_leave_rows_out(
    session: queries.TableSession, ending: str, told: bool
) -> None:
    note = await _note(session, f"industry_a, deaths_c FROM a1 ORDER BY deaths_c DESC {ending}")
    assert (queries.LEFT_OUT in note) == told


@pytest.mark.parametrize(
    ("select", "told"),
    [
        # Farming alone gives its rate, so its parts cannot stand for it.
        ("item_a, rate_d FROM a1 WHERE row_kind = 'data' ORDER BY rate_d DESC", "rate_d"),
        ("max(rate_d) FROM a1 t WHERE t.row_group = 'Industry'", "rate_d"),
        # Its parts give its claims, unless the query leaves those parts out as well.
        ("item_a, claims_c FROM a1 WHERE row_kind = 'data'", ""),
        ("item_a, claims_c FROM a1 WHERE row_kind = 'data' AND part_b IS NULL", "claims_c"),
        ("claims_c FROM a1 WHERE row_kind = 'data' AND _row IN (4, 11)", "claims_c"),
        ("* FROM a1 WHERE row_kind = 'data'", "rate_d"),
        ("rate_d FROM (SELECT rate_d FROM a1 WHERE row_kind = 'data') ORDER BY 1", "rate_d"),
        # A query about other rows does not lack it.
        ("rate_d FROM a1 WHERE row_kind = 'data' AND item_a = 'Mining'", ""),
        ("claims_c FROM a1 WHERE row_kind = 'data' AND row_group LIKE 'Injury%'", ""),
        ("item_a, rate_d FROM a1 WHERE row_kind <> 'total'", ""),
        ("item_a, rate_d FROM a1", ""),
    ],
)
async def test_a_group_left_out_with_every_row_giving_its_figure_is_named(
    monkeypatch: pytest.MonkeyPatch, select: str, told: str
) -> None:
    note = await _note(_session(monkeypatch, split()), select)
    missed = query_labels.MISSED.format(rows=f"Farming ({told})")
    assert (missed in note) if told else ("leaves out" not in note)


@pytest.mark.parametrize(
    ("select", "told"),
    [
        ("sum(claims_c) FROM a1 WHERE row_kind = 'data'", True),
        ("sum(claims_c) FROM a1 WHERE row_kind = 'data' AND row_group LIKE 'Injury%'", False),
        # Each breakdown's own sum is the total.
        (
            (
                "split_part(row_group, ' · ', 1) AS way, sum(claims_c) FROM a1 "
                "WHERE row_kind = 'data' GROUP BY way"
            ),
            False,
        ),
    ],
)
async def test_a_sum_over_several_breakdowns_of_one_total_is_told(
    monkeypatch: pytest.MonkeyPatch, select: str, told: bool
) -> None:
    note = await _note(_session(monkeypatch, split()), select)
    assert (query_labels.OVER.format(columns="claims_c") in note) == told


@pytest.mark.parametrize(
    ("figure", "wholes", "parts", "more"),
    [
        # Figures rounded to hundreds, or to threes at random, miss their total by that alone.
        (19_800, [19_600], [6_600, 6_600, 6_600], False),
        (60, [54], [33, 12, 12, 3], False),
        (223.4, [223.3], [154.1, 69.3], False),
        (446.5, [223.3], [154.1, 69.2, 120.2, 103.0], True),
        (231.7, [223.3], [150.2, 40.1, 20.3, 21.1], True),
        (0.30001, [0.1, 0.2], [0.10001, 0.2], False),
        # A negative part lets the others pass their total.
        (12, [10], [12, -2], False),
    ],
)
def test_only_a_sum_past_what_rounding_explains_exceeds_its_total(
    figure: float, wholes: list[float], parts: list[float], more: bool
) -> None:
    assert exceeds(figure, wholes, parts) == more
