from datetime import UTC, datetime

from bson import ObjectId

from knowledge_assistant.chat.graph import Analysis, _counts, route
from knowledge_assistant.chat.memory import context_message, split_turns
from knowledge_assistant.chat.titles import clean, due
from knowledge_assistant.indexing.summary import MIN_PAGE_CHARS, excerpt
from knowledge_assistant.retrieval.catalog import card


def test_context_keeps_full_answers_without_citation_markers() -> None:
    answer = {"role": "assistant", "content": "The cap is IDR 1,500,000 [1][2].\n\nMore " * 60}
    role, text = context_message(answer)
    assert role == "ai"
    assert "[1]" not in text and "\n" not in text
    assert len(text) > 800 and text.endswith("More")
    assert context_message({"role": "user", "content": "Hi [1]"}) == ("human", "Hi [1]")


def test_messages_group_into_turns() -> None:
    found = [{"role": r} for r in ("user", "assistant", "user", "assistant", "user")]
    assert [len(turn) for turn in split_turns(found)] == [2, 2, 1]


def test_titles_are_due_at_powers_of_two_and_cleaned() -> None:
    assert [turn for turn in range(1, 20) if due(turn)] == [1, 2, 4, 8, 16]
    assert not due(0)
    assert clean('  "Travel claims for managers."  ') == "Travel claims for managers"
    assert len(clean("word " * 40)) <= 60


def test_a_catalog_card_cites_the_first_page_with_its_summary() -> None:
    document = {
        "_id": ObjectId(),
        "space_id": "hr",
        "filename": "Leave Policy.pdf",
        "source_format": "pdf",
        "page_count": 4,
        "summary": "Annual, sick and special leave.",
        "processing": {"finished_at": datetime(2026, 10, 10, 19, 30, tzinfo=UTC)},
    }
    source = card(document, {"hr": "HR"})
    assert (source["page_start"], source["page_end"], source["chunk_id"]) == (1, 1, None)
    facts, summary = source["text"].split("\n")
    assert facts == "HR · PDF · 4 pages · indexed 11 Oct 2026"
    assert summary == "Annual, sick and special leave."


def test_a_description_reads_the_opening_of_every_page() -> None:
    pages = [f"Page {n}. " + "x" * 2000 for n in range(1, 101)]
    text = excerpt(pages)
    assert "Page 100. " in text
    assert len(text) == 100 * MIN_PAGE_CHARS + 99 * len("\n\n")
    assert len(excerpt(pages[:4])) == 4 * 2000 + 3 * len("\n\n")


def test_catalog_questions_take_their_own_route() -> None:
    def analysis(in_scope: bool, intent: str) -> Analysis:
        return Analysis(
            in_scope=in_scope,
            language="en",
            intent=intent,
            catalog_topic="",
            question="q",
            entity_keywords=[],
            theme_keywords=[],
            reasoning_effort="low",
            visualization_effort="low",
            unsafe=False,
        )

    assert route({"analysis": analysis(True, "catalog")}) == "catalog"
    assert route({"analysis": analysis(True, "knowledge")}) == "retrieve"
    assert route({"analysis": analysis(False, "catalog")}) == "refuse"
    counts = _counts(
        {"finance": 4, "hr": 3, "marketing": 2},
        ["finance"],
        {"finance": "Finance", "hr": "HR", "marketing": "Marketing"},
    )
    assert counts.split("; ") == [
        "Finance 4",
        "HR 3 (not searched in this chat)",
        "Marketing 2 (not searched in this chat)",
    ]
