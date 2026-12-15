"""What a query's reply says of the labels and periods the query names, returns or reads."""

import pytest

from knowledge_assistant.tables import query_labels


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
