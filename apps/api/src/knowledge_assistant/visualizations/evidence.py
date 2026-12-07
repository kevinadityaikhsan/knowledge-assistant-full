"""The sources a visual answer stands on, and its text as reviewers read it."""

import json

from knowledge_assistant.tables.cited_cells import sheet_fields


def evidence(sources: list[dict]) -> list[dict]:
    return [{**source, "n": index + 1} for index, source in enumerate(sources)]


def visual_citations(sources: list[dict]) -> list[dict]:
    return [
        {
            "n": s["n"],
            "document_id": s["document_id"],
            "filename": s["filename"],
            "page_start": s["page_start"],
            "page_end": s["page_end"],
            "snippet": s["text"][:200],
            **sheet_fields(s),
        }
        for s in sources
    ]


def answer_for_review(text: str, visual: dict | None) -> str:
    if not visual:
        return text
    return (
        text
        + "\n\nDrawn on the reader's screen:\n"
        + json.dumps(
            {
                "title": visual.get("title", ""),
                "activities": [item.get("content") for item in visual.get("activities", [])],
            },
            ensure_ascii=False,
        )[:24_000]
    )
