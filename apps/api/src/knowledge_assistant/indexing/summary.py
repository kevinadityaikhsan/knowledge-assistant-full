"""A short description of each document, for the document catalog and the document details."""

from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.usage.tracker import UsageTracker

DESCRIBE_SYSTEM = """You describe company documents for a document catalog.
Write two sentences on what the document covers: its subject, and the rules, forms, amounts or
procedures it sets out. Write in the document's language. Reply with the description only."""

EXCERPT_CHARS = 8000
MIN_PAGE_CHARS = 300


def excerpt(page_texts: list[str]) -> str:
    """The opening of every page, so the description covers the whole document: EXCERPT_CHARS
    shared out among the pages, and at least MIN_PAGE_CHARS of each."""
    budget = max(MIN_PAGE_CHARS, EXCERPT_CHARS // max(1, len(page_texts)))
    return "\n\n".join(text[:budget] for text in page_texts)


async def describe(filename: str, page_texts: list[str], tracker: UsageTracker) -> str:
    message = await chat_model("summarize").ainvoke(
        [("system", DESCRIBE_SYSTEM), ("human", f"File name: {filename}\n\n{excerpt(page_texts)}")],
        config={"callbacks": [tracker]},
    )
    return " ".join(message.text.split())
