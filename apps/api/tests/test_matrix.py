"""Policy matrix blocks: clauses verified under headings in passages, or marked unverified."""

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat import generation, stream
from knowledge_assistant.visualizations import matrix
from knowledge_assistant.visualizations.matrix import MAX_POINTS, UNVERIFIED
from knowledge_assistant.visualizations.models import FigureRefused

FIXTURE = Path(__file__).resolve().parents[2] / "web" / "tests" / "figure-matrix.json"
HEADER = (
    "| Parents are expected to: | Schools are expected to: | Academy trustees and governing "
    "bodies are expected to: | Local authorities are expected to: |\n|---|---|---|---|\n"
)
PERSISTENT = {
    "document_id": "d1",
    "chunk_id": "c7",
    "filename": "School attendance responsibilities - August 2024.pdf",
    "page_start": 7,
    "page_end": 7,
    "section": "Persistently absent pupils",
    "text": "# Persistently absent pupils\n\n"
    + HEADER
    + "| Work with the school. | Continue support as for pupils at risk of becoming persistently "
    "absent and:<br><br>Where absence becomes persistent, put additional targeted support in "
    "place to remove any barriers. Where necessary this includes working with partners.<br><br>"
    "Where support is not working, being engaged with or appropriate, work with the local "
    "authority on legal intervention. | Regularly review attendance data. | Work jointly with "
    "the school to provide formal support options including attendance contracts and education "
    "supervision orders. |\n\n7",
}
SEVERE = {
    **PERSISTENT,
    "chunk_id": "c8",
    "page_start": 8,
    "page_end": 8,
    "section": "Severely absent pupils",
    "text": "# Severely absent pupils\n\n"
    + HEADER
    + "| Work with the school. | Continue support as for persistently absent pupils and:<br><br>"
    "Agree a joint approach for all severely absent pupils with the local authority. | Regularly "
    "review attendance data. | Continue support as for persistently absent pupils and:<br><br>All "
    "services should make this group the top priority for support. This may include a whole "
    "family plan. |\n\n8",
}
SCHOOLS, AUTHORITIES = "Schools are expected to:", "Local authorities are expected to:"


def cell(row: int, column: int, source: int, quote: str, heading: str) -> dict:
    return {"row": row, "column": column, "source": source, "quote": quote, "heading": heading}


def run_matrix(call: dict, sources: list[dict]) -> dict:
    return matrix.compare(call, sources)[1]


def texts(content: dict, row: int, column: int) -> list[str]:
    return [point["text"] for point in content["matrix"]["cells"][row][column]["points"]]


CALL = {
    "title": "Support for persistent and severe absence",
    "rows": ["Schools", "Local authorities"],
    "columns": ["Persistently absent", "Severely absent"],
    "cells": [
        cell(1, 1, 1, "put additional targeted support in place", SCHOOLS),
        cell(1, 2, 2, "Agree a joint approach for all severely absent pupils", SCHOOLS),
        cell(2, 1, 1, "provide formal support options", AUTHORITIES),
        cell(2, 2, 2, "make this group the top priority for support", AUTHORITIES),
    ],
}


def test_each_cell_shows_its_whole_sentence_heading_and_page() -> None:
    content = run_matrix(CALL, [PERSISTENT, SEVERE])
    if os.environ.get("UPDATE_FIXTURES"):
        FIXTURE.write_text(json.dumps(content, indent=2) + "\n", "utf-8", newline="\n")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == content
    assert texts(content, 0, 0) == [
        (
            "Where absence becomes persistent, put additional targeted support in place to remove "
            "any barriers. Where necessary this includes working with partners."
        )
    ]
    assert content["matrix"]["cells"][0][1]["points"] == [
        {
            "text": (
                "Agree a joint approach for all severely absent pupils with the local authority."
            ),
            "heading": "Schools are expected to",
            "section": "Severely absent pupils",
            "source": 2,
            "page": 8,
        }
    ]
    assert texts(content, 1, 1) == [
        (
            "All services should make this group the top priority for support. This may include "
            "a whole family plan."
        )
    ]
    assert content["matrix"]["cells"][1][0]["points"][0]["page"] == 7
    assert content["sources"] == [1, 2] and content["matrix"]["caveats"] == []


def test_a_cell_lists_each_distinct_point_and_counts_quotations_it_leaves_out() -> None:
    duties = [
        cell(1, 1, 1, "Continue support as for pupils at risk", SCHOOLS),
        cell(1, 1, 1, "put additional targeted support in place", SCHOOLS),
        # A second quotation from the same point shows that point once.
        cell(1, 1, 1, "Where necessary this includes working with partners", SCHOOLS),
        # Another actor's duty under the schools' heading is left out and counted.
        cell(1, 1, 1, "provide formal support options", SCHOOLS),
    ]
    content = run_matrix({**CALL, "cells": [*duties, *CALL["cells"][1:]]}, [PERSISTENT, SEVERE])
    shown = texts(content, 0, 0)
    assert [text.split(" ")[0] for text in shown] == ["Continue", "Where"]
    assert shown[1].startswith("Where absence becomes persistent")
    assert content["matrix"]["caveats"] == [
        "1 quotation was not found under its heading and is left out."
    ]
    legal = cell(1, 1, 1, "work with the local authority on legal intervention", SCHOOLS)
    with pytest.raises(FigureRefused, match=f"at most {MAX_POINTS} points"):
        run_matrix({**CALL, "cells": [legal] * (MAX_POINTS + 1)}, [PERSISTENT, SEVERE])


def test_each_bullet_of_a_table_cell_is_a_point_of_its_own() -> None:
    bullets = "• Strong stepladder provided.<br>• Staff shown how to use it.<br>• Shoes worn."
    source = {
        **PERSISTENT,
        "text": f"| Control | Action |\n|---|---|\n| {bullets} | Remind staff. |",
    }
    quotes = [
        cell(1, 1, 1, "Strong stepladder provided", "Control"),
        cell(1, 2, 1, "Staff shown how to use it", "Control"),
        cell(2, 1, 1, "• Strong stepladder provided.<br>• Staff shown how to use it.", "Control"),
    ]
    content = run_matrix({**CALL, "cells": quotes}, [source])
    first, second = "Strong stepladder provided.", "Staff shown how to use it."
    assert (texts(content, 0, 0), texts(content, 0, 1)) == ([first], [second])
    assert texts(content, 1, 0) == [first, second]


def test_a_quotation_spanning_two_points_shows_each_of_them() -> None:
    joined = (
        "Where absence becomes persistent, put additional targeted support in place to remove any "
        "barriers.<br><br>Where support is not working, being engaged with or appropriate, work "
        "with the local authority on legal intervention."
    )
    call = {**CALL, "cells": [cell(1, 1, 1, joined, SCHOOLS), *CALL["cells"][1:]]}
    content = run_matrix(call, [PERSISTENT, SEVERE])
    shown = texts(content, 0, 0)
    assert [text.split(",")[0] for text in shown] == [
        "Where absence becomes persistent",
        "Where support is not working",
    ]
    assert content["matrix"]["caveats"] == []


def test_a_single_quotation_expanding_past_the_point_limit_is_refused() -> None:
    points = [f"Duty number {n} applies in full to every school." for n in range(1, MAX_POINTS + 2)]
    passage = {
        **PERSISTENT,
        "text": f"| {SCHOOLS}: |\n|---|\n| {'<br><br>'.join(points)} |",
    }
    joined = "<br><br>".join(points)
    with pytest.raises(FigureRefused, match=f"at most {MAX_POINTS} points"):
        run_matrix({**CALL, "cells": [cell(1, 1, 1, joined, SCHOOLS)]}, [passage, SEVERE])


def test_a_condition_in_the_same_sentence_stays_visible() -> None:
    call = {
        **CALL,
        "cells": [cell(1, 1, 1, "work with the local authority on legal intervention", SCHOOLS)],
    }
    [[first, _], _] = run_matrix(call, [PERSISTENT, SEVERE])["matrix"]["cells"]
    assert first["points"][0]["text"].startswith("Where support is not working, being engaged with")


@pytest.mark.parametrize(
    "wrong",
    [
        cell(1, 2, 2, "make this group the top priority for support", SCHOOLS),
        cell(1, 2, 2, "agree a shared plan for severely absent pupils", SCHOOLS),
        cell(1, 2, 1, "Agree a joint approach for all severely absent pupils", SCHOOLS),
        cell(1, 2, 2, "Agree", SCHOOLS),
        cell(1, 2, 9, "Agree a joint approach for all severely absent pupils", SCHOOLS),
    ],
)
def test_a_clause_that_is_not_where_the_model_says_reads_as_unverified(wrong: dict) -> None:
    call = {**CALL, "cells": [*CALL["cells"][:1], wrong]}
    content = run_matrix(call, [PERSISTENT, SEVERE])
    assert content["matrix"]["cells"][0][1] == {"points": []}
    assert content["matrix"]["caveats"] == [f"3 of 4 cells: {UNVERIFIED.lower()}."]
    assert content["sources"] == [1]


def test_prose_clauses_verify_against_the_heading_above_them() -> None:
    prose = {
        "filename": "Guide.pdf",
        "page_start": 3,
        "page_end": 3,
        "section": "Introduction",
        "text": "Opening.\n\n## Severe absence\n\nPupils missing 50% or more need a joint plan.",
    }
    call = {
        "title": "Severe absence",
        "rows": ["Pupils"],
        "columns": ["Missing 50% or more"],
        "cells": [cell(1, 1, 1, "missing 50% or more need a joint plan", "Severe absence")],
    }
    built = run_matrix(call, [prose])
    assert built["matrix"]["cells"][0][0]["points"][0]["heading"] == "Severe absence"
    wrong = {**call, "cells": [{**call["cells"][0], "heading": "Introduction"}]}
    with pytest.raises(FigureRefused, match="None of the clauses"):
        run_matrix(wrong, [prose])
    with pytest.raises(FigureRefused, match="states 90"):
        run_matrix({**call, "columns": ["Missing 90% or more"]}, [prose])


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"cells": [CALL["cells"][0]] * (MAX_POINTS + 1)}, "at most"),
        (
            {"cells": [cell(3, 1, 1, "put additional targeted support in place", SCHOOLS)]},
            "outside",
        ),
        ({"rows": ["Schools in 2024", "Local authorities"]}, "states 2024"),
        ({"extra": "label"}, "Invalid call"),
    ],
)
def test_calls_the_passages_cannot_support_are_refused(change: dict, reason: str) -> None:
    with pytest.raises(FigureRefused, match=reason):
        run_matrix({**CALL, **change}, [PERSISTENT, SEVERE])


def test_spreadsheet_sources_hold_no_clauses() -> None:
    table = {**SEVERE, "worksheet": "Table 1.1"}
    with pytest.raises(FigureRefused, match="None of the clauses"):
        run_matrix({**CALL, "cells": CALL["cells"][1:2]}, [PERSISTENT, table])


async def test_a_matrix_call_draws_on_the_server_and_its_passages_are_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Model:
        def __init__(self) -> None:
            self.tools: list = []
            self.turns = iter(
                [
                    AIMessageChunk(
                        content="Severe absence adds a joint approach.",
                        tool_calls=[{"name": "CompareClauses", "id": "mx", "args": CALL}],
                    ),
                    AIMessageChunk(content=" Both rely on the local authority."),
                ]
            )

        def bind_tools(self, tools: list, **_: object) -> Self:
            self.tools = tools
            return self

        def bind(self, **_: object) -> Self:
            return self

        async def astream(self, _: list) -> AsyncIterator[AIMessageChunk]:
            yield next(self.turns)

    model = Model()
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: model)
    monkeypatch.setattr(generation.diagrams, "guidance", AsyncMock(return_value=""))
    other = {**PERSISTENT, "document_id": "d2", "filename": "Other.pdf"}
    state = {
        "question": "Compare persistent and severe absence support",
        "analysis": SimpleNamespace(intent="knowledge", question="Compare"),
        "sources": [PERSISTENT, SEVERE, other],
        "ui_available": True,
    }
    events: list[dict] = []
    result = await generation.respond(state, "Answer.", "low", events.append)
    assert model.tools == [matrix.TOOL]
    [activity] = result["visualization"]["activities"]
    assert activity["content"]["matrix"]["kind"] == "matrix"
    assert activity["content"]["sources"] == [1, 2]
    room = {"_id": ObjectId(), "title_source": "user", "space_ids": ["school"]}
    monkeypatch.setattr(stream, "chatrooms", SimpleNamespace(find_one=AsyncMock(return_value=room)))
    active = AsyncMock(side_effect=lambda message, _: message["visualization_sources"])
    monkeypatch.setattr(stream.visuals, "active_sources", active)
    run = stream.AnswerRun(room, {"_id": ObjectId()}, "Compare", None)
    run.status, run.sources, run.visualization = (
        "completed",
        state["sources"],
        result["visualization"],
    )
    snapshots = await run.check_visual()
    assert len(snapshots) == 1
    assert snapshots[0]["data"]["content"]["matrix"]["kind"] == "matrix"
    assert [s["filename"] for s in run.visual["visualization_sources"]] == [
        PERSISTENT["filename"]
    ] * 2


def one_cell(text: str, quote: str, heading: str, **call: object) -> dict:
    """A one-cell matrix call over one passage, built for a single check."""
    passage = {"document_id": "d9", "filename": "Guide.pdf", "page_start": 1, "text": text}
    arguments = {"title": "Duties", "rows": ["Schools"], "columns": ["Duty"]} | call
    clause = cell(1, 1, 1, quote, heading)
    return run_matrix({**arguments, "cells": [clause]}, [passage])


ACTORS = (
    "| Actor | Severe absence |\n|---|---|\n"
    "| Parents | Must ensure their child attends school daily. |\n"
    "| Schools | Must provide intensive support to the family. |"
)


def test_a_row_is_named_by_the_first_line_of_its_header() -> None:
    table = (
        "| Hazard | Control |\n|---|---|\n"
        "| **Slips**<br><br>Doorways and spillages. | Mats are used. |\n"
        "| | Spills are cleaned. |\n"
        "| **Fire**<br>Faulty electrics. | Exits are kept clear. |"
    )
    assert texts(one_cell(table, "Mats are used", "Slips · Control"), 0, 0) == ["Mats are used."]
    assert texts(one_cell(table, "Spills are cleaned", "Slips · Control"), 0, 0)
    with pytest.raises(FigureRefused, match="None of the clauses"):
        one_cell(table, "Mats are used", "Fire · Control")


def test_a_shared_column_header_does_not_verify_another_rows_clause() -> None:
    with pytest.raises(FigureRefused, match="None of the clauses"):
        one_cell(ACTORS, "Must provide intensive support", "Severe absence")
    with pytest.raises(FigureRefused, match="None of the clauses"):
        one_cell(ACTORS, "Must provide intensive support", "Parents · Severe absence")
    content = one_cell(ACTORS, "Must provide intensive support", "Schools · Severe absence")
    assert texts(content, 0, 0) == ["Must provide intensive support to the family."]


@pytest.mark.parametrize(
    ("text", "quote", "heading", "clause"),
    [
        (
            "## Severe absence\nSchools must agree a joint\napproach with the authority.",
            "must agree a joint approach",
            "Severe absence",
            "Schools must agree a joint approach with the authority.",
        ),
        (
            "Actor | Duty\n---|---\nSchools | Must agree a joint approach now.",
            "Must agree a joint approach",
            "Duty",
            "Must agree a joint approach now.",
        ),
        (
            "| Duty |\n|---|\n| Must agree a support plan.<br>Unless an order is already issued. |",
            "Must agree a support plan",
            "Duty",
            "Must agree a support plan. Unless an order is already issued.",
        ),
        (
            "## Duty\nMust attend meetings; exceptions apply where medically certified.",
            "Must attend meetings",
            "Duty",
            "Must attend meetings; exceptions apply where medically certified.",
        ),
        (
            "## Duty\nSchools must offer support (e.g. Early Help) unless an order applies. Next.",
            "must offer support",
            "Duty",
            "Schools must offer support (e.g. Early Help) unless an order applies.",
        ),
    ],
)
def test_wrapped_paragraphs_bare_tables_and_conditions_stay_whole(
    text: str, quote: str, heading: str, clause: str
) -> None:
    assert texts(one_cell(text, quote, heading), 0, 0) == [clause]


@pytest.mark.parametrize(
    "labels",
    [{"title": "   "}, {"rows": ["Schools", "schools "]}, {"columns": ["   "]}],
)
def test_empty_or_repeated_labels_are_refused(labels: dict) -> None:
    with pytest.raises(FigureRefused, match="title|label"):
        one_cell(ACTORS, "Must ensure their child attends", "Parents · Severe absence", **labels)


def test_a_row_header_inside_another_word_does_not_name_it() -> None:
    plan = (
        "| Actor | Duties |\n|---|---|\n"
        "| Plan | Review the plan each term with the family. |\n"
        "| LA | Issue a formal notice after ten sessions. |"
    )
    with pytest.raises(FigureRefused, match="None of the clauses"):
        one_cell(plan, "Issue a formal notice", "Plan · Duties")
    assert texts(one_cell(plan, "Issue a formal notice", "LA · Duties"), 0, 0)
