import json
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from bs4 import BeautifulSoup

from knowledge_assistant.chat import proof
from knowledge_assistant.clients.llm import Refused
from knowledge_assistant.decisions import ChoiceAnswer, DecisionResult, NoulAnswer
from knowledge_assistant.indexing import chunking, extract, page_breaks, statements
from knowledge_assistant.lineage import acting
from knowledge_assistant.shared.html import PAGE_BREAK, cited, printed, seen
from knowledge_assistant.shared.table_grid import laid_out
from knowledge_assistant.usage.tracker import UsageTracker


@pytest.fixture(autouse=True)
def run() -> Iterator[None]:
    """Each test runs in one indexing run, whose activity every kept answer names."""
    with acting("chunk-run"):
        yield


HEAD = "<thead><tr><th>Hazard</th><th>Action</th></tr></thead>"
PAGES = [
    "<p>It could result in:</p><footer><p>Page 1</p></footer>",
    (
        f"<header><p>HSE</p></header><ul><li>a leak;</li></ul><table>{HEAD}"
        "<tr><td>Falls</td><td>Fit guards</td></tr></table>"
    ),
    "<table><tr><td></td><td>through the roof</td></tr></table><h2>Fire</h2>",
    "<p>Test alarms weekly.</p>",
]


def _rewrites(monkeypatch: pytest.MonkeyPatch, rows: list) -> AsyncMock:
    """luna's rewrite of a cut row's bands, as the given rows."""
    model = MagicMock(ainvoke=AsyncMock(return_value=page_breaks.JoinedRows(rows=rows)))
    built = MagicMock(with_structured_output=lambda *_, **__: model)
    monkeypatch.setattr(page_breaks, "chat_model", lambda *_, **__: built)
    return model.ainvoke


def _answer(found: NoulAnswer | ChoiceAnswer) -> DecisionResult:
    usage = {"input_tokens": 1, "output_tokens": 1}
    answers = {"goes_on": found.model_dump()}
    found = {"model": "jev", "answers": answers, "usage": usage, "answer": "answer"}
    return DecisionResult.model_validate(found)


async def test_jev_judges_how_each_page_break_whose_sides_could_be_one_piece_goes_on(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    row = {"row": 0.8, "table": 0.15, "apart": 0.05}
    answers = {
        "noul": _answer(NoulAnswer(type="noul", noul=0.9)),
        "choice": _answer(
            ChoiceAnswer(type="choice", choice="row", probabilities=row, confidence=0.7)
        ),
    }
    asked: list[dict] = []

    async def judge(payload: dict) -> DecisionResult:
        asked.append(payload)
        return answers[payload["questions"]["goes_on"]["type"]]

    decide = MagicMock(ainvoke=AsyncMock(side_effect=judge))
    monkeypatch.setattr(page_breaks, "decide", MagicMock(with_config=lambda **_: decide))
    joined_row = f"<tr><td>Falls</td><td>Fit guards {PAGE_BREAK}through the roof</td></tr>"
    _rewrites(monkeypatch, [page_breaks.JoinedRow(html=joined_row, printed_on="both")])
    with acting("chunk-run"):
        pages, joined = await page_breaks.continued(PAGES, UsageTracker())
    # The cut row is written whole, so only the sentence is left for code to join.
    assert joined == {0: "text"}
    # Each break judged is a decision of the run, named by the page it ends, with its cutoff.
    made = sorted(
        lineage_records["decisions"].rows.values(), key=lambda d: d["subject"]["page_break"]
    )
    assert [(d["subject"]["page_break"], d["cutoff"], d["outcome"]) for d in made] == [
        (1, page_breaks.GOES_ON, "text"),
        (2, None, "row"),
    ]
    assert made[0]["rests_on"] == [{"answer": "answer", "question": "goes_on"}]
    # The cut row's rewrite is kept as luna's answer, under the run that shaped the passages.
    [rewrite] = lineage_records["answers"].rows.values()
    assert rewrite["task"] == "extract" and rewrite["activities"] == ["chunk-run"]
    assert "Fit guards through the roof" in printed(pages[1]) and "<table" not in pages[2]
    # A heading never goes on with the page before, so the third page break is never asked.
    assert [payload["state"] for payload in asked] == [
        {"ending": "<p>It could result in:</p>", "next": "<li>a leak;</li>"},
        {
            "ending": "<table><tr><th>Hazard</th><th>Action</th></tr>"
            "<tr><td>Falls</td><td>Fit guards</td></tr></table>",
            "next": "<table><tr><td></td><td>through the roof</td></tr></table>",
        },
    ]
    assert {payload["model"] for payload in asked} == {"decide_indexing"}
    passages = chunking.chunk_pages(pages, joined)
    assert seen(passages[0]["text"]) == "It could result in:\na leak;\nPage 1"
    assert passages[1]["page_end"] == 3 and passages[1]["carried"] == []


def test_a_table_that_goes_on_in_a_row_of_its_own_keeps_that_row_under_its_group() -> None:
    first = f"<table>{HEAD}<tr><td>Falls</td><td>Fit guards</td></tr></table>"
    group = '<tr><th colspan="2" scope="rowgroup">Fire</th></tr>'
    second = f"<table>{HEAD}{group}<tr><td>Smoke</td><td>Test alarms</td></tr></table>"
    one, two = chunking.chunk_pages([first, second], {0: "table"})
    assert (one["page_end"], seen(two["text"]).split("\n")[1:]) == (
        1,
        ["Fire", "Smoke\tTest alarms"],
    )


def test_a_cut_row_carried_back_leaves_its_spanning_cells_over_the_rows_they_cover() -> None:
    titles = "<tr><th>Hazard</th><th>Who</th><th>Action</th></tr>"
    cut = "<tr><td>Falls</td><td>Staff could fall through</td><td>Agree</td></tr>"
    first = f"<table>{titles}{cut}</table>"
    second = (
        f'<table>{titles}<tr><td rowspan="2"></td><td rowspan="2">roof lights.</td>'
        "<td>Require an assessment</td></tr><tr><td>Put up signs</td></tr></table>"
    )
    one, two = chunking.chunk_pages([first, second], {0: "row"})
    assert "rowspan" not in one["text"] and one["page_end"] == 2
    left = laid_out(BeautifulSoup(two["text"], "html.parser").table)
    placed = {printed(str(cell.tag)): cell.columns.start for cell in left if cell.tag.name == "td"}
    assert placed == {"": 0, "roof lights.": 1, "Put up signs": 2}


def test_tables_of_other_widths_are_judged_and_a_join_they_cannot_take_fails() -> None:
    first = f"<table>{HEAD}<tr><td>Falls</td><td>Fit guards</td></tr></table>"
    second = "<table><tr><td>Fire</td><td>Test alarms</td><td>Weekly</td></tr></table>"
    soups = [BeautifulSoup(page, "html.parser") for page in (first, second)]
    assert 0 in page_breaks.breaks(soups)
    with pytest.raises(ValueError, match="reads 2 columns there and 3 on the next page"):
        chunking.chunk_pages([first, second], {0: "table"})


async def test_a_cut_row_luna_rewrites_keeps_every_sign_and_the_page_of_each_row(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    titles = "<tr><th>Hazard</th><th>Who</th><th>Action</th></tr>"
    cut = "<tr><td>Falls</td><td>Staff could fall through</td><td>Agree</td></tr>"
    rest = (
        '<tr><td rowspan="2"></td><td rowspan="2">roof lights.</td><td>Require</td></tr>'
        "<tr><td>Put up signs</td></tr>"
    )
    pages = [f"<table>{titles}{cut}</table>", f"<table>{titles}{rest}</table><p>Fire</p>"]

    def sides() -> tuple:
        return page_breaks.breaks([BeautifulSoup(page, "html.parser") for page in pages])[0]

    end, start = sides()
    whole = (
        f'<tr><td rowspan="3">Falls</td><td rowspan="3">Staff could fall through {PAGE_BREAK}'
        "roof lights.</td>"
    )
    rows = [
        page_breaks.JoinedRow(html=f"{whole}<td>Agree</td></tr>", printed_on="both"),
        page_breaks.JoinedRow(html="<tr><td>Require</td></tr>", printed_on="next"),
        page_breaks.JoinedRow(html="<tr><td>Put up signs</td></tr>", printed_on="next"),
    ]
    _rewrites(monkeypatch, rows)
    found = await page_breaks._rewritten(end, start, UsageTracker())
    assert found == rows
    first = end[1].find_parent("table")
    page_breaks._placed(end, start, found)
    one, _ = chunking.chunk_pages([str(first), "<p>Fire</p>"], {})
    # A row printed on the next page is cited there, and the joined row on the page it begins.
    assert (one["page_end"], one["carried"]) == (2, [2, 3])
    # A rewrite that changes or adds a sign, or puts a page's words on the other, is refused.
    unmarked = whole.replace(PAGE_BREAK, "")
    misplaced = unmarked.replace("Staff could", f"Staff {PAGE_BREAK}could")
    for wrong in (
        [page_breaks.JoinedRow(html=f"{whole}<td>Agreed</td></tr>", printed_on="both"), *rows[1:]],
        [rows[0], page_breaks.JoinedRow(html="<tr><td>Agree</td></tr>", printed_on="next")],
        # A row on both pages must say where the next page's words begin, and say it right.
        [
            page_breaks.JoinedRow(html=f"{unmarked}<td>Agree</td></tr>", printed_on="both"),
            *rows[1:],
        ],
        [
            page_breaks.JoinedRow(html=f"{misplaced}<td>Agree</td></tr>", printed_on="both"),
            *rows[1:],
        ],
    ):
        _rewrites(monkeypatch, wrong)
        # The sound rewrite kept above would answer the same request, so each is asked afresh.
        lineage_records["answers"].rows.clear()
        with pytest.raises(ValueError, match="changes its printed signs"):
            await page_breaks._rewritten(*sides(), UsageTracker())


async def test_a_sentence_a_page_break_cuts_is_quoted_on_each_page_that_prints_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = ["<p>The report informs. This</p>", "<p>allows the authorities to act. Next rule.</p>"]
    [chunk] = chunking.chunk_pages(pages, {0: "text"})
    assert PAGE_BREAK in chunk["text"] and seen(chunk["text"]).count("This allows") == 1
    texts = ["The report informs.", "This allows the authorities to act.", "Next rule."]
    # The three statements begin at words 0, 3 and 9 of the block, the break between 3 and 4.
    firsts = [(0, "The"), (3, "This"), (9, "Next")]
    said = [statements.Pointed(first=n, first_word=w, label=0, leads=False) for n, w in firsts]
    reply = statements.Split(blocks=[statements.Block(id=0, statements=said)])
    model = MagicMock(ainvoke=AsyncMock(return_value=reply))
    built = MagicMock(with_structured_output=lambda *_, **__: model)
    monkeypatch.setattr(statements, "chat_model", lambda *_, **__: built)
    held, _ = await statements.divide(chunk | {"seq": 0}, UsageTracker())
    # The split model reads the passage as it prints, and a sentence past the break is on page 2.
    assert PAGE_BREAK not in model.ainvoke.await_args.args[0][1][1]
    assert [statement["page"] for statement in held] == [1, 1, 2]
    quotes = proof.quoted(held, [texts[1], texts[2]])
    assert quotes[0]["parts"] == [
        {"text": "This", "page": 1},
        {"text": "allows the authorities to act.", "page": 2},
    ]
    assert quotes[0]["text"] == texts[1] and (quotes[1]["page"], "parts" in quotes[1]) == (2, False)
    # A fact quotes its places the same way, and the model citing them never sees a mark.
    marked, found = extract.places(chunk | {"id": "c1", "statements": json.dumps(held)})
    assert PAGE_BREAK not in marked and PAGE_BREAK not in cited(chunk["text"], held).marked
    assert [(place.page, len(place.parts)) for place in found.values()] == [(1, 0), (1, 2), (2, 0)]


def test_a_table_of_numbers_alone_that_a_page_break_cuts_is_offered_to_the_judge() -> None:
    head = "<table><tr><th>Year</th><th>Cases</th></tr><tr><td>2020</td><td>1,310</td></tr></table>"
    rest = "<table><tr><td>2021</td><td>1,402</td></tr></table><footer><p>12</p></footer>"
    [(end, start)] = page_breaks.breaks(
        [BeautifulSoup(head, "html.parser"), BeautifulSoup(rest, "html.parser")]
    ).values()
    assert (end[0], start[0]) == ("row", "row")
    assert start[1].get_text(" ") == "2021 1,402"


@pytest.mark.parametrize(
    "written",
    [
        "<tr><td>a</td></tr><tr><td>b</td></tr>",
        "Fire<tr><td>exits</td></tr>",
        '<tr><td class="cut">a</td></tr>',
        "<tr><td>a<span>b</span></td></tr>",
        f"<tr><td>10<sup>9{PAGE_BREAK}</sup>/L</td></tr>",
    ],
    ids=[
        "two rows",
        "text outside the row",
        "presentational attributes",
        "another span",
        "a page break in a raised mark",
    ],
)
def test_a_rewritten_row_that_is_not_one_row_of_a_records_cells_is_refused(written: str) -> None:
    with pytest.raises(Refused, match="one table row"):
        page_breaks._row(written)


def test_a_rewritten_row_is_kept_as_the_html_standard_parses_it_in_its_table() -> None:
    written = f"<tr><td>R&D<td>Fire {PAGE_BREAK}exits</tr>"
    assert page_breaks._row(written) == f"<tr><td>R&amp;D</td><td>Fire {PAGE_BREAK}exits</td></tr>"
