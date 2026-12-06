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


def _reviewed(activity: dict) -> dict:
    """What judges read of a drawn visual: form, titles and values, or a diagram's code."""
    content = activity.get("content") or {}
    if activity.get("activityType") != "knowledge-figure":
        return content
    views = [
        {
            "drawn_as": v["spec"]["form"],
            "title": v["spec"]["title"],
            "caption": v["spec"]["caption"],
            "facts": v["facts"],
            "rows": (v["spec"].get("table") or {}).get("rows"),
        }
        for v in content.get("views", [])
    ]
    return {"views": views, "matrix": content.get("matrix")}


def answer_for_review(text: str, visual: dict | None) -> str:
    if not visual:
        return text
    return (
        text
        + "\n\nDrawn on the reader's screen:\n"
        + json.dumps(
            {
                "title": visual.get("title", ""),
                "activities": [_reviewed(item) for item in visual.get("activities", [])],
            },
            ensure_ascii=False,
        )[:24_000]
    )
