import pytest

from knowledge_assistant.chat.citations import build_citations, cited_numbers, drop_invalid_markers
from knowledge_assistant.chat.prompts import format_sources
from knowledge_assistant.documents.citations import citation_out

SOURCES = [
    {
        "chunk_id": "c1",
        "document_id": "d1",
        "filename": "Policy.pdf",
        "page_start": 1,
        "page_end": 1,
        "text": "First source.",
    },
    {
        "chunk_id": "c2",
        "document_id": "d2",
        "filename": "Form.pdf",
        "page_start": 3,
        "page_end": 4,
        "text": "Second   source\nwith spacing.",
    },
]


def test_cited_numbers_keep_first_appearance_order() -> None:
    assert cited_numbers("A [2] B [1][2] C [3]") == [2, 1, 3]


def test_markers_without_a_source_are_dropped() -> None:
    assert drop_invalid_markers("Yes [1] and [7].", 2) == "Yes [1] and ."


def test_citations_point_to_the_numbered_sources() -> None:
    citations = build_citations("See [2], not [9].", SOURCES)

    assert citations == [
        {
            "n": 2,
            "document_id": "d2",
            "filename": "Form.pdf",
            "page_start": 3,
            "page_end": 4,
            "chunk_id": "c2",
            "snippet": "Second source with spacing.",
            "unconfirmed": False,
        }
    ]


def test_a_citation_says_whether_its_passage_holds_what_nothing_confirmed() -> None:
    [cited] = build_citations("Yes [1].", [{**SOURCES[0], "unconfirmed": True}])
    assert cited["unconfirmed"] and citation_out(cited, {})["unconfirmed"]


def test_a_query_citation_carries_its_cells_and_a_passage_only_its_range() -> None:
    queried = {**SOURCES[0], "worksheet": "T", "cell_range": "A1:C9", "chunk_id": None, "cells": []}
    [query] = build_citations("[1]", [queried])
    assert (query["worksheet"], query["cell_range"], query["cells"]) == ("T", "A1:C9", [])
    passage = {**SOURCES[0], "worksheet": "Notes", "cell_range": "A2:B2"}
    [cited] = build_citations("[1]", [passage])
    assert (cited["cell_range"], "cells" in cited) == ("A2:B2", False)
    [plain] = build_citations("[1]", [{**SOURCES[0], "cells": ["A1"]}])
    assert "worksheet" not in plain and "cells" not in plain


def test_a_snippet_shows_the_signs_its_passage_prints_and_no_marks() -> None:
    text = (
        "<h2>Dose</h2><p>&gt;5 mg: call <b>a doctor</b>.</p>"
        "<table><tr><td>|Z|</td><td>2*500 mg<br>daily</td></tr></table>"
    )
    [citation] = build_citations("Yes [1].", [{**SOURCES[0], "text": text}])
    assert citation["snippet"] == "Dose >5 mg: call a doctor. |Z| 2*500 mg daily"


def test_passages_stand_under_their_document_in_page_order_with_their_own_numbers() -> None:
    def passage(document: str, page: int) -> dict:
        page_of = {"page_start": page, "page_end": page, "text": f"text {document}{page}"}
        return {"document_id": document, "filename": "Assessment.pdf", **page_of}

    given = format_sources([passage("a", 7), passage("b", 1), passage("a", 2)])
    assert given.split("\n\n") == [
        "# Document: Assessment.pdf",
        "[3] p. 2\ntext a2",
        "[1] p. 7\ntext a7",
        "# Document: Assessment.pdf",
        "[2] p. 1\ntext b1",
    ]


def test_what_a_document_is_stands_once_under_its_name() -> None:
    def passage(document: str, page: int, **more: str) -> dict:
        page_of = {"page_start": page, "page_end": page, "text": f"text {document}{page}"}
        return {"document_id": document, "filename": f"{document}.pdf", **page_of, **more}

    described = passage("a", 2, summary="The bakery's safety assessment.")
    given = format_sources([passage("a", 1), passage("b", 1), described])
    assert given.split("\n\n") == [
        "# Document: a.pdf\nThe bakery's safety assessment.",
        "[1] p. 1\ntext a1",
        "[3] p. 2\ntext a2",
        "# Document: b.pdf",
        "[2] p. 1\ntext b1",
    ]


CITED = {
    "n": 1,
    "document_id": "d",
    "filename": "Guide.pdf",
    "snippet": "Dose",
    "page_start": 4,
    "page_end": 5,
    "unconfirmed": False,
}


@pytest.mark.parametrize(
    ("statuses", "status"), [({"d": "inactive"}, "inactive"), ({}, "deleted")], ids=["kept", "gone"]
)
def test_a_citation_names_its_documents_state(statuses: dict[str, str], status: str) -> None:
    # A document no longer stored was deleted since the answer cited it.
    assert citation_out(CITED, statuses)["document_status"] == status
