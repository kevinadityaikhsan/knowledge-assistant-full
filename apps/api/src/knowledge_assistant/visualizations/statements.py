"""What an answer may state about a drawn visual, and which of its numbers nothing supports."""

import json
import re

from knowledge_assistant.documents import notation
from knowledge_assistant.visualizations.design import Frame

NUMBER = re.compile(r"(?<![\w/])-?\d[\d.,]*(?![\w/])")


def places_of(texts: list[str | None]) -> int:
    """The most decimals among values written in English notation."""
    return max((len(d) for t in texts if t for d in re.findall(r"\.(\d+)", t)), default=0)


def gap(a: float, b: float, kind: str, places: int) -> str:
    """A difference between two values as they are displayed, so it matches their labels."""
    gap = round(round(a, places) - round(b, places), places)
    return f"{gap:+,.{places}f}" + (" percentage points" if kind == "percent" else "")


def _trend_facts(frame: Frame, places: int) -> dict:
    found = {}
    for s in frame.series:
        points = [p for p in zip(frame.axis, s.values, s.shown, strict=True) if p[1] is not None]
        if len(points) >= 2:
            found[s.name] = {
                "first": f"{points[0][2]} in {points[0][0]}",
                "last": f"{points[-1][2]} in {points[-1][0]}",
                "change": gap(points[-1][1], points[0][1], frame.kind, places),
                "highest": max(points, key=lambda p: p[1])[0],
                "lowest": min(points, key=lambda p: p[1])[0],
                "last_change": gap(points[-1][1], points[-2][1], frame.kind, places),
            }
    return {"series": found}


def facts(frame: Frame) -> dict:
    """The numbers the prose may state, computed at the displayed precision."""
    places = places_of([t for s in frame.series for t in s.shown])
    if not frame.series:
        return {}
    if len(frame.axis) > 1 and (frame.task == "trend" or frame.wide):
        return _trend_facts(frame, places)
    lead = frame.series[-1]
    items = [i for i in zip(frame.axis, lead.values, lead.shown, strict=True) if i[1] is not None]
    if not items:
        return {}
    ranks = sorted(items, key=lambda i: -i[1])
    found: dict = {"values": {label: text for label, _, text in ranks}}
    found |= {"largest": ranks[0][0], "smallest": ranks[-1][0]}
    if len(frame.series) > 1:
        found["by_series"] = {
            s.name: dict(zip(frame.axis, s.shown, strict=True)) for s in frame.series
        }
    whole = frame.whole.values[0] if frame.whole else None
    if frame.whole:
        found["whole"] = f"{frame.whole.name} {frame.whole.shown[0]}"
    if frame.task == "share" and frame.kind == "percent" and not frame.whole:
        whole = 100.0
    if whole and frame.task in ("share", "breakdown"):
        found["share_of_whole"] = {label: f"{v / whole * 100:.1f}%" for label, v, _ in items}
    wanted = {name.casefold() for name in frame.focus}
    subject = next((i for i in ranks if i[0].casefold() in wanted), ranks[0])
    if subject[0].casefold() in wanted:
        found["focus"] = {"item": subject[0], "rank": f"{ranks.index(subject) + 1} of {len(ranks)}"}
    found["compared_with"] = {
        label: gap(subject[1], value, frame.kind, places)
        + (
            f", {round(subject[1], places) / round(value, places):.1f} times"
            if round(value, places)
            else ""
        )
        for label, value, _ in ranks
        if label != subject[0]
    }
    return found


def _readings(token: str) -> set[float]:
    found = set()
    for text in (token.replace(",", ""), token.replace(".", "").replace(",", ".")):
        try:
            found.add(float(text))
        except ValueError:
            continue
    return found


def in_language(stated: object, language: str) -> object:
    """The facts with their numbers as the answer writes them, and the items' names unchanged."""
    if isinstance(stated, dict):
        names = ("largest", "smallest", "item")
        return {k: v if k in names else in_language(v, language) for k, v in stated.items()}
    return notation.in_language(stated, language) if isinstance(stated, str) else stated


def untraceable(
    prose: str, question: str, content: dict, results: dict, sources: list
) -> list[str]:
    """Prose numbers found in neither the results, the facts, the question nor a cited passage."""
    texts = [question, json.dumps(content.get("views", []), ensure_ascii=False)]
    texts += [s.get("text", "") for s in sources]
    texts += [json.dumps(r.get("rows", []), default=str) for r in results.values()]
    known = {
        value for text in texts for token in NUMBER.findall(text) for value in _readings(token)
    }
    found = []
    for token in (t.rstrip(".,") for t in NUMBER.findall(re.sub(r"\[\d+\]", "", prose))):
        digits = len(re.split(r"[.,]", token)[-1]) if re.search(r"[.,]\d+$", token) else 0
        if not any(abs(round(k, digits) - v) < 1e-9 for v in _readings(token) for k in known):
            found.append(token)
    return found
