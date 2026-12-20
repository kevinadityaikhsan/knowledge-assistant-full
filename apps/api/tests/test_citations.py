from knowledge_assistant.chat.citations import build_citations, cited_numbers, drop_invalid_markers
from knowledge_assistant.chat.prompts import format_sources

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
        }
    ]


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
