from knowledge_assistant.chat.memory import context_message, split_turns
from knowledge_assistant.chat.titles import clean, due
from knowledge_assistant.indexing.summary import MIN_PAGE_CHARS, excerpt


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


def test_a_description_reads_the_opening_of_every_page() -> None:
    # A page's words count, and the marks around them neither count nor are cut.
    pages = [f"<p>Page {n}. " + "x" * 2000 + "</p>" for n in range(1, 101)]
    text = excerpt(pages)
    assert "Page 100. " in text and "<" not in text
    assert len(text) == 100 * MIN_PAGE_CHARS + 99 * len("\n\n")
    assert len(excerpt(pages[:4])) == 4 * 2000 + 3 * len("\n\n")
