"""Grounded source bundles and native generative-UI snapshots."""

import json

from knowledge_assistant.visualizations.models import VISUAL_TYPE, FigureRefused, UiCode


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


def figure(title: str, views: list[dict]) -> dict:
    used = sorted({n for view in views for n in view["sources"]})
    found = {"kind": "visual", "status": "ready", "title": title, "views": views, "sources": used}
    if len(views) > 1:
        found["state"] = {"task": "overview"}
    elif views[0]["form"] == "matrix":
        found["state"] = {"task": "clauses"}
    if len(json.dumps(found, ensure_ascii=False).encode()) > 65_536:
        raise FigureRefused("The visual exceeds its size limit. Show fewer rows or views.")
    return found


def figure_activity(activity_id: str, content: dict) -> dict:
    return {"id": activity_id, "role": "activity", "activityType": VISUAL_TYPE, "content": content}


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


def answer_for_review(text: str, visual: dict | None) -> str:
    if not visual:
        return text
    return (
        text
        + "\n\nInteractive answer source:\n"
        + json.dumps(
            {"title": visual.get("title", ""), "activities": visual.get("activities", [])},
            ensure_ascii=False,
        )[:24_000]
    )
