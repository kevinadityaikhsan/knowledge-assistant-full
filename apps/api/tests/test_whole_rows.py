"""What a query is told when it adds up a group or a total together with rows these hold."""

import json
from unittest.mock import AsyncMock

import pytest
from table_specs import read, role, sheet, table

from knowledge_assistant.tables import queries
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.tables.structure import RowRole

ROWS = [
    ["Level", "Industry", "Deaths", "Injuries"],
    ["All", "Every industry", 9, 30],
    ["Section", "Farming", 2, 10],
    ["Division", "Crops", 2, 10],
    ["Section", "Offices and schools", 5, 12],
    ["Section", "Offices", 4, 5],
    ["Division", "Law", 4, 5],
    ["Section", "Schools", 1, 7],
    ["Division", "Primary", 1, 7],
    ["Section", "Mining", 2, 8],
    ["Division", "Coal", 2, 8],
]
SECTIONS = "level_a = 'Section'"
SUM = "SELECT sum(deaths_c) FROM a1 WHERE"
DATA = f"{SUM} row_kind = 'data'"


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> queries.TableSession:
    columns = [role("A", "category", "Level"), role("B", "category", "Industry")]
    columns += [role("C", "count", "Deaths"), role("D", "count", "Injuries")]
    total = RowRole(role="total", level=0, rows=[2], column="", text="")
    [found] = read(sheet(ROWS), table("A1:D11", columns, rows=[total]))
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([found])))
    return queries.TableSession({"a1": ({"_id": "d", "filename": "a.xlsx"}, card(0, found))})


@pytest.mark.parametrize(
    ("sql", "told"),
    [
        (f"{SUM} {SECTIONS}", "Section Offices and schools"),
        (f"SELECT count(*) AS n FROM a1 WHERE {SECTIONS}", "Section Offices and schools"),
        (
            f"WITH s AS (SELECT deaths_c AS n FROM a1 WHERE {SECTIONS}) SELECT sum(n) FROM s",
            "Section Offices and schools",
        ),
        ("SELECT avg(deaths_c) FROM a1 WHERE row_kind <> 'subtotal'", "the total"),
        (f"{SUM} industry_b IN ('Mining', 'Coal')", "Section Mining"),
        # A condition can name a part the query defines before it.
        (
            f"WITH f AS (SELECT 5 AS n) {SUM} {SECTIONS} AND _row >= (SELECT n FROM f)",
            "Section Offices and schools",
        ),
        # The groups, or the rows, hold none of each other.
        (f"{SUM} _row IN (3, 10)", ""),
        (DATA, ""),
        # The greatest of the rows read is one of them, and a list adds up none.
        (f"SELECT max(deaths_c) FROM a1 WHERE {SECTIONS}", ""),
        (f"SELECT _row, industry_b, deaths_c FROM a1 WHERE {SECTIONS}", ""),
        # Each part reads rows of its own.
        (f"SELECT ({DATA}) / ({SUM} _row = 2) AS share", ""),
        # A part that needs the rows around it is left unread and still answers.
        (f"SELECT ({DATA} AND _row > a._row) AS n FROM a1 a WHERE row_kind = 'total'", ""),
    ],
)
async def test_adding_up_a_group_beside_rows_it_holds_is_told(
    session: queries.TableSession, sql: str, told: str
) -> None:
    reply = json.loads(await session.run_sql({"sql": sql}, {}, []))
    await session.close()
    note = reply.get("note", "")
    assert reply["rows"]
    assert (f"include {told} beside rows already held" in note) if told else "include" not in note
