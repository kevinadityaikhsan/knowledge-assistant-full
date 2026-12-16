"""What a query is told when its conditions or its LIMIT keep rows out of its result."""

import json
from unittest.mock import AsyncMock

import pytest
from table_specs import read, role, sheet, table

from knowledge_assistant.tables import queries
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.tables.structure import RowRole

ROWS = [["Industry", "Year", "Deaths"], ["All", "2025", 9], ["Farming", "2025", 2]]
ROWS += [["Mining", "2025", 7], ["Farming", "2024", 3]]
EVERY = "No row meets every condition."


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> queries.TableSession:
    columns = [role("A", "category", "Industry"), role("B", "period", "Year")]
    columns += [role("C", "count", "Deaths")]
    total = RowRole(role="total", level=0, rows=[2], column="", text="")
    [found] = read(sheet(ROWS), table("A1:C5", columns, rows=[total]))
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([found])))
    return queries.TableSession({"a1": ({"_id": "d", "filename": "a.xlsx"}, card(0, found))})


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
    reply = json.loads(await session.run_sql({"sql": f"SELECT {select}"}, {}, []))
    await session.close()
    note = reply.get("note", "")
    assert note.startswith(told) if told else EVERY not in note
    assert ("Rows exist" in note) == ("Rows exist" in told)


@pytest.mark.parametrize(
    ("ending", "told"),
    [("LIMIT 2", True), ("LIMIT 9", False), ("LIMIT 9 OFFSET 1", True), ("LIMIT 50%", True)],
)
async def test_only_a_result_its_limit_fills_is_said_to_leave_rows_out(
    session: queries.TableSession, ending: str, told: bool
) -> None:
    sql = f"SELECT industry_a, deaths_c FROM a1 ORDER BY deaths_c DESC {ending}"
    reply = json.loads(await session.run_sql({"sql": sql}, {}, []))
    await session.close()
    assert (queries.LEFT_OUT in reply.get("note", "")) == told
