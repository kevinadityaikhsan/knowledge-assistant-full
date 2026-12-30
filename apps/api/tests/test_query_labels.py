"""What a query's reply says of the labels and periods the query names, returns or reads."""

import json
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from table_specs import read, role, sheet, table

from knowledge_assistant.tables import queries, query_labels
from knowledge_assistant.tables.store import card, workbook
from knowledge_assistant.tables.structure import Mark


def test_a_query_of_two_ends_of_a_trend_names_the_periods_between_that_no_result_holds() -> None:
    years = ["2014/15", "2015/16", "2016/17", "2017/18"]
    card = {"columns": [{"name": "period", "type": "period", "values": years}]}
    ends = "SELECT rate FROM a1 WHERE period IN ('2014/15', '2017/18')"

    def note(sql: str, rows: list[list]) -> str:
        return query_labels.skipped(sql, [card], {"q1": {"rows": rows}})

    held = [["2014/15", 4.0], ["2017/18", 4.2]]
    assert note(ends, held).startswith("The table also holds 2015/16 and 2016/17,")
    # Every period named, a range, one period alone or periods read already leave nothing to say.
    for sql in (
        f"SELECT rate FROM a1 WHERE period IN ({', '.join(map(repr, years))})",
        "SELECT rate FROM a1 WHERE period BETWEEN '2014/15' AND '2017/18'",
        "SELECT rate FROM a1 WHERE period >= '2014/15' AND period <= '2017/18'",
        "SELECT rate FROM a1 WHERE period = '2014/15'",
    ):
        assert note(sql, held) == ""
    assert note(ends, [[year, 4.0] for year in years]) == ""


@pytest.mark.parametrize(
    ("where", "returned", "told"),
    [
        ("year = '2025/26'", [], ["2025/26: Provisional"]),
        ("year = '2018/19'", [], []),
        ("industry = 'Farming'", ["2018/19"], ["Farming: Excludes fishing"]),
        ("year = '2018/19'", ["Farming"], ["Farming: Excludes fishing"]),
        # A sum over every period, or over a range of them, reads the marked ones unnamed.
        ("industry = 'Mining'", [], ["2025/26: Provisional", "2019/20, 2020/21: Pandemic"]),
        ("year >= '2018/19'", [], ["2025/26: Provisional", "2019/20, 2020/21: Pandemic"]),
    ],
)
def test_a_query_is_told_the_marks_of_what_it_names_returns_or_sums(
    where: str, returned: list[str], told: list[str]
) -> None:
    years = ["2018/19", "2019/20", "2020/21", "2025/26"]
    noted = {"2025/26": "Provisional", "2019/20": "Pandemic", "2020/21": "Pandemic"}
    noted |= {"Farming": "Excludes fishing", "2018/19": ""}
    card = {
        "columns": [
            {"name": "year", "type": "period", "values": years},
            {"name": "industry", "type": "category"},
        ],
        "marks": [{"plain": plain, "note": note} for plain, note in noted.items()],
    }
    sql = f"SELECT sum(deaths) FROM a1 WHERE {where}"
    assert query_labels.marked(sql, [[cell, 4.0] for cell in returned], card) == told
    assert query_labels.marked(sql, [], {"columns": []}) == []


async def test_a_rate_of_zero_is_told_with_the_counts_of_zero_beside_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows: list[list] = [["Area", "Pupils", "Absent", "Absence rate"]]
    rows += [["City", 0, 0, 0.0], ["Rutland", 2630, 186, 3.9], ["Slough", 900, 0, 0.0]]
    columns = [role("A", "category", "Area"), role("B", "count", "Pupils")]
    columns += [role("C", "count", "Absent"), role("D", "percent", "Absence rate")]
    [found] = read(sheet(rows), table("A1:D4", columns))
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([found])))
    document = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    session = queries.TableSession({"a1": (document, card(0, found))})

    async def note(sql: str) -> str:
        reply = await session.run_sql({"sql": sql}, {}, [])
        assert reply.startswith("{"), reply
        return json.loads(reply).get("note", "")

    try:
        told = await note("SELECT area_a, absence_rate_d FROM a1 ORDER BY absence_rate_d")
        assert "a count of 0: City in pupils_b, absent_c; Slough in absent_c." in told
        assert "City in pupils_b" in await note(
            "SELECT area_a FROM a1 ORDER BY absence_rate_d LIMIT 1"
        )
        assert "City in pupils_b" in await note("SELECT min(absence_rate_d) AS least FROM a1")
        # A query without a rate of 0, or that reads a count itself, shows all there is to tell.
        for sql in (
            "SELECT area_a, absence_rate_d FROM a1 WHERE area_a = 'Rutland'",
            "SELECT area_a, pupils_b, absence_rate_d FROM a1",
            "SELECT area_a, pupils_b FROM a1",
        ):
            assert "count of 0" not in await note(sql)
    finally:
        await session.close()


async def test_a_count_of_zero_in_another_period_is_not_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows: list[list] = [["Area", "Pupils 2020", "Pupils 2021", "Absence 2020", "Absence 2021"]]
    rows += [["City", 50, 0, 4.1, 0.0], ["Rutland", 60, 70, 3.8, 3.9]]
    columns = [role("A", "category", "Area")]
    columns += [role("B", "count", "Pupils", period="2020")]
    columns += [role("C", "count", "Pupils", period="2021")]
    columns += [role("D", "percent", "Absence", period="2020")]
    columns += [role("E", "percent", "Absence", period="2021")]
    [found] = read(sheet(rows), table("A1:E3", columns))
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([found])))
    document = {"_id": ObjectId(), "filename": "Absence.xlsx"}
    session = queries.TableSession({"a1": (document, card(0, found))})
    try:
        for year, told in (("2020", False), ("2021", True)):
            sql = f"SELECT area_a, absence FROM a1 WHERE period = '{year}'"
            reply = await session.run_sql({"sql": sql}, {}, [])
            assert reply.startswith("{"), reply
            assert ("City in pupils" in reply) is told
    finally:
        await session.close()


async def test_a_query_that_reads_a_sign_in_place_of_a_value_is_told_its_meaning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marks = [Mark(letter="B", mark="[k]", note="Less than 1%")]
    cells = sheet([["Industry", "Share"], ["Farming", 4], ["Mining", "[k]"]])
    columns = [role("A", "category", "Industry"), role("B", "percent", "Share")]
    [found] = read(cells, table("A1:B3", columns, marks=marks))
    monkeypatch.setattr(queries.storage, "get_file", AsyncMock(return_value=workbook([found])))
    session = queries.TableSession({"a1": ({"_id": "d", "filename": "a.xlsx"}, card(0, found))})
    try:
        for industry, told in (("Farming", False), ("Mining", True)):
            sql = f"SELECT share_b FROM a1 WHERE industry_a = '{industry}'"
            reply = json.loads(await session.run_sql({"sql": sql}, {}, []))
            assert ("[k]: Less than 1%" in reply.get("note", "")) is told, reply
    finally:
        await session.close()
