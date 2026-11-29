"""Deterministic chart encodings and answer facts for bound tabular evidence."""

import re
from decimal import Decimal


def order(label: str) -> tuple:
    return tuple(
        int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", label)
    )


def change(value: float, baseline: float) -> float:
    return float(Decimal(str(value)) - Decimal(str(baseline)))


def stat_change(series: list[dict]) -> dict | None:
    if len(series) != 2 or not all(line.get("period") for line in series):
        return None
    before, after = series
    return {
        "period": before["period"],
        "value": change(after["points"][0]["value"], before["points"][0]["value"]),
    }


def _range(values: list[float]) -> dict:
    low, high = min(values), max(values)
    padding = (high - low) * 0.12 or max(abs(high) * 0.025, 0.01)
    return {"min": round(low - padding, 8), "max": round(high + padding, 8)}


def _encoding(task: str, form: str | None, count: int, series: list[dict], periods: bool) -> str:
    if form == "table" or task == "table":
        return "table"
    if count == len(series) == 1:
        return "stat"
    if form == "line" or (task == "trend" and form is None):
        tracks = [[p["value"] for p in line["points"] if p["value"] is not None] for line in series]
        if len(tracks) > 1 and form != "line" and all(tracks):
            ranges = [max(track) - min(track) for track in tracks]
            middles = [min(track) + width / 2 for track, width in zip(tracks, ranges, strict=True)]
            if max(middles) - min(middles) > max(ranges) * 3:
                return "small-multiples"
        return "line"
    if len(series) == 1:
        return "bar"
    if task == "share":
        return "stacked-bar"
    if len(series) == 2 and periods and not form:
        return "dumbbell"
    return "grouped-bar"


def _sorted_indices(items: list[str], series: list[dict], task: str, ordered: bool) -> list[int]:
    indices = list(range(len(items)))
    if ordered or task == "trend":
        return sorted(indices, key=lambda index: order(items[index]))
    if task == "table":
        return indices
    values = series[-1]["points"]
    return sorted(
        indices,
        key=lambda at: (
            task == "share" and items[at].casefold() in {"other", "others", "lainnya"},
            -(values[at]["value"] if values[at]["value"] is not None else float("-inf")),
        ),
    )


def design(
    task: str,
    requested: str | None,
    items: list[str],
    series: list[dict],
    focus: list[str],
    *,
    ordered: bool,
    periods: bool,
) -> dict:
    form = _encoding(task, requested, len(items), series, periods)
    indices = _sorted_indices(items, series, "table" if form == "table" else task, ordered)
    if form != "table" and len(indices) > 12:
        indices = indices[:10]
    shown_items = [items[at] for at in indices]
    matches = {text.casefold() for text in focus}
    view = {
        "form": form,
        "items": shown_items,
        "series": [
            {
                **line,
                "emphasis": line["name"].casefold() in matches,
                "points": [
                    {**line["points"][at], "emphasis": items[at].casefold() in matches}
                    for at in indices
                ],
            }
            for line in series
        ],
        "omitted": len(items) - len(indices),
        "height": max(84, 28 * len(indices) + 24),
    }
    if form in {"line", "small-multiples"}:
        points = [
            p["value"] for line in view["series"] for p in line["points"] if p["value"] is not None
        ]
        view.update(axis=_range(points), height=220)
        if form == "small-multiples":
            for line in view["series"]:
                track = [p["value"] for p in line["points"] if p["value"] is not None]
                line["axis"] = _range(track)
    return view


def _trend(values: list[dict]) -> dict:
    first, last = values[0], values[-1]
    return {
        "first": first,
        "last": last,
        "change": change(last["value"], first["value"]),
        "highest": max(values, key=lambda item: item["value"]),
        "lowest": min(values, key=lambda item: item["value"]),
        "latest_change": change(last["value"], values[-2]["value"]) if len(values) > 1 else None,
    }


def _comparison(values: list[dict], focus: set[str]) -> dict:
    ranked = sorted(values, key=lambda item: -item["value"])
    return {
        "highest": ranked[0],
        "lowest": ranked[-1],
        "focus": [
            {
                **item,
                "rank": 1 + sum(other["value"] > item["value"] for other in ranked),
                "comparisons": [
                    {
                        "item": other["item"],
                        "difference": change(item["value"], other["value"]),
                        "ratio": round(item["value"] / other["value"], 3)
                        if other["value"]
                        else None,
                    }
                    for other in ranked
                    if other is not item
                ],
            }
            for item in ranked
            if item["item"].casefold() in focus
        ],
    }


def facts(view: dict, task: str, focus: list[str], whole: float | None) -> list[dict]:
    found = []
    for series in view["series"]:
        values = [
            {"item": label, "value": point["value"], "shown": point["shown"]}
            for label, point in zip(view["items"], series["points"], strict=True)
            if isinstance(point["value"], (float, int))
        ]
        if not values:
            continue
        detail = {}
        if task == "trend":
            detail = _trend(values)
        elif task == "compare":
            detail = _comparison(values, {text.casefold() for text in focus})
        elif task in {"share", "breakdown"} and whole:
            for item in values:
                item["share_percent"] = round(100 * item["value"] / whole, 2)
            detail = {"whole": whole, "largest": max(values, key=lambda item: item["value"])}
        found.append(
            {
                "series": series["name"],
                "values": values,
                **detail,
                "difference_unit": "percentage points"
                if series.get("unit") == "percent"
                else series.get("unit"),
            }
        )
    return found
