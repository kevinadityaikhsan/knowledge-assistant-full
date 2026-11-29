"""Grounded source bundles and native generative-UI snapshots."""

import json

from knowledge_assistant.visualizations.models import UiCode


def evidence(sources: list[dict]) -> list[dict]:
    return [{**source, "n": index + 1} for index, source in enumerate(sources)]


def activity(call: dict) -> dict:
    if call["name"] != "generateSandboxedUi":
        raise ValueError("Unsupported frontend tool.")
    code = UiCode.model_validate(call["args"])
    return {
        "id": f"{call['id']}-activity",
        "role": "activity",
        "activityType": "open-generative-ui",
        "content": {
            "initialHeight": code.initial_height,
            "generating": False,
            "css": code.css,
            "cssComplete": True,
            "html": [code.html],
            "htmlComplete": True,
            "jsFunctions": code.js_functions,
            "jsFunctionsComplete": True,
            "jsExpressions": code.js_expressions,
            "jsExpressionsComplete": True,
        },
    }


def visual_citations(sources: list[dict]) -> list[dict]:
    return [
        {
            "n": s["n"],
            "document_id": s["document_id"],
            "filename": s["filename"],
            "page_start": s["page_start"],
            "page_end": s["page_end"],
            "snippet": s["text"][:200],
            **{key: s[key] for key in ("worksheet", "cell_range") if s.get(key)},
        }
        for s in sources
    ]


def _reviewed(activity: dict) -> dict:
    """What judges read of a drawn visual: titles, captions and facts, or a diagram's code."""
    content = activity.get("content") or {}
    if activity.get("activityType") != "knowledge-figure":
        return content
    views = [
        {"title": v["spec"]["title"], "caption": v["spec"]["caption"], "facts": v["facts"]}
        for v in content.get("views", [])
    ]
    return {"views": views, "matrix": content.get("matrix")}


def answer_for_review(text: str, visual: dict | None) -> str:
    if not visual:
        return text
    return (
        text
        + "\n\nInteractive answer source:\n"
        + json.dumps(
            {
                "title": visual.get("title", ""),
                "activities": [_reviewed(item) for item in visual.get("activities", [])],
            },
            ensure_ascii=False,
        )[:24_000]
    )
