"""Server-computed analytical insights, units and verified headlines for native figures."""

import re
from typing import Literal

from pydantic import BaseModel

NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
PERCENT_TEXT = re.compile(r"\bpercent(?:age)?\b|\(%\)", re.I)
DISALLOWED_HEADLINE = re.compile(r"[\u2014\U0001F300-\U0001FAFF\u2600-\u27BF]")
PERCENT_UNITS = {"%", "pct", "percent", "percentage"}
HEADLINE_CHARS = 140


class Extreme(BaseModel):
    """One standout bound datum from the figure's primary series."""

    label: str
    value: float
    shown: str


class BarInsights(BaseModel):
    """Deterministic summary metrics computed from a bar figure's bound values."""

    highest: Extreme | None = None
    lowest: Extreme | None = None
    spread: float | None = None
    spread_text: str | None = None
    multiple: float | None = None
    mean: float | None = None
    baseline_label: str | None = None
    baseline_value: float | None = None
    baseline_shown: str | None = None


class LineDelta(BaseModel):
    """Deterministic start-to-end change for one series of a line figure."""

    name: str
    first_period: str
    last_period: str
    first_shown: str
    last_shown: str
    delta: float
    delta_text: str
    pct_change: float | None = None
    direction: Literal["up", "down", "flat"]


class LineInsights(BaseModel):
    """Deterministic summary metrics computed from a line figure's bound series."""

    series_deltas: list[LineDelta] = []
    highest_latest: Extreme | None = None
    lowest_latest: Extreme | None = None
    largest_move: LineDelta | None = None


def _normalize_unit(raw: str | None) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.casefold() in PERCENT_UNITS:
        return "%"
    return text


def infer_unit(columns: list[dict], shared: list[str]) -> str | None:
    """The shared display unit for selected value columns without altering displayed cells."""
    explicit = [_normalize_unit(column.get("unit")) for column in columns]
    present = {unit for unit in explicit if unit}
    if len(present) == 1 and all(explicit):
        return next(iter(present))
    if present:
        return None
    if any(PERCENT_TEXT.search(text) for text in shared):
        return "%"
    headers = [column.get("header") or "" for column in columns]
    if headers and all(PERCENT_TEXT.search(text) for text in headers):
        return "%"
    return None


def _places(shown: list[str | None]) -> int:
    found = [
        len(match.group(1))
        for text in shown
        if text
        for match in [re.search(r"\.(\d+)", text)]
        if match
    ]
    return max(found) if found else 0


def format_delta(delta: float, unit: str | None, places: int, *, signed: bool = True) -> str:
    """Format a server-computed difference at the dataset's displayed precision."""
    rounded = round(delta, places)
    if rounded == 0:
        rounded = 0.0
    sign = "+" if signed and rounded > 0 else "-" if rounded < 0 else ""
    magnitude = f"{abs(rounded):,.{places}f}"
    suffix = " pp" if unit == "%" else ""
    return f"{sign}{magnitude}{suffix}"


def _resolve_index(name: str | None, labels: list[str]) -> int | None:
    if not name or not name.strip():
        return None
    wanted = name.strip().casefold()
    for at, label in enumerate(labels):
        if label.strip().casefold() == wanted:
            return at
    return None


def resolve_label(name: str | None, labels: list[str]) -> tuple[str | None, int | None]:
    """The canonical bound label and its index, or (None, None) when absent."""
    at = _resolve_index(name, labels)
    return (labels[at], at) if at is not None else (None, None)


def bar_insights(
    labels: list[str],
    series: list[dict],
    unit: str | None,
    baseline_index: int | None,
) -> tuple[BarInsights, list[float]]:
    """Deterministic comparison metrics for a bar figure and their numeric values for headlines."""
    first = series[0]
    values: list[float | None] = first["values"]
    shown: list[str | None] = first["shown"]
    places = _places(shown)
    peers = [
        (at, labels[at], value, shown[at] or str(value))
        for at, value in enumerate(values)
        if value is not None and at != baseline_index
    ]
    if not peers:
        peers = [
            (at, labels[at], value, shown[at] or str(value))
            for at, value in enumerate(values)
            if value is not None
        ]
    numbers: list[float] = [v for s in series for v in s["values"] if v is not None]
    out = BarInsights()
    if baseline_index is not None and values[baseline_index] is not None:
        out.baseline_label = labels[baseline_index]
        out.baseline_value = values[baseline_index]
        out.baseline_shown = shown[baseline_index] or str(values[baseline_index])
    if len(peers) >= 2:
        hi = max(peers, key=lambda item: item[2])
        lo = min(peers, key=lambda item: item[2])
        spread = hi[2] - lo[2]
        out.highest = Extreme(label=hi[1], value=hi[2], shown=hi[3])
        out.lowest = Extreme(label=lo[1], value=lo[2], shown=lo[3])
        out.spread = round(spread, 6)
        out.spread_text = format_delta(spread, unit, places, signed=False)
        out.mean = round(sum(item[2] for item in peers) / len(peers), 4)
        numbers.extend([spread, out.mean])
        if lo[2] > 0 and hi[2] / lo[2] >= 1.1:
            out.multiple = round(hi[2] / lo[2], 1)
            numbers.append(hi[2] / lo[2])
        # Ratios and shares between positive peer bars support verified composition headlines.
        if all(item[2] > 0 for item in peers):
            total = sum(item[2] for item in peers)
            numbers.extend((item[2] / total) * 100 for item in peers)
            if hi[2] > 0:
                numbers.extend((item[2] / hi[2]) * 100 for item in peers)
    return out, numbers


def _shown_number(text: str | None) -> float | None:
    if not text:
        return None
    cleaned = text.strip().replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _line_delta(
    periods: list[str], line: dict, unit: str | None, places: int
) -> tuple[LineDelta | None, list[float]]:
    points = [
        (at, value, line["shown"][at] or str(value))
        for at, value in enumerate(line["values"])
        if value is not None
    ]
    if len(points) < 2:
        return None, []
    first_at, first_val, first_shown = points[0]
    last_at, last_val, last_shown = points[-1]
    delta = last_val - first_val
    rounded = round(delta, places)
    direction: Literal["up", "down", "flat"] = (
        "up" if rounded > 0 else "down" if rounded < 0 else "flat"
    )
    pct_change = round((delta / first_val) * 100, 1) if unit != "%" and first_val > 0 else None
    nums = [abs(delta), delta]
    first_disp, last_disp = _shown_number(first_shown), _shown_number(last_shown)
    if first_disp is not None and last_disp is not None:
        nums.append(abs(last_disp - first_disp))
    if pct_change is not None:
        nums.extend([abs(pct_change), pct_change])
    item = LineDelta(
        name=line["name"],
        first_period=periods[first_at],
        last_period=periods[last_at],
        first_shown=first_shown,
        last_shown=last_shown,
        delta=round(delta, 6),
        delta_text=format_delta(delta, unit, places, signed=True),
        pct_change=pct_change,
        direction=direction,
    )
    return item, nums


def line_insights(
    periods: list[str],
    lines: list[dict],
    unit: str | None,
    baseline_index: int | None,
) -> tuple[LineInsights, list[float]]:
    """Deterministic trend metrics for a line figure and their numeric values for headlines."""
    all_shown = [text for line in lines for text in line["shown"]]
    places = _places(all_shown)
    numbers: list[float] = [v for line in lines for v in line["values"] if v is not None]
    deltas: list[LineDelta] = []
    latest_peers: list[Extreme] = []
    peer_deltas: list[LineDelta] = []
    for at, line in enumerate(lines):
        delta, extra = _line_delta(periods, line, unit, places)
        numbers.extend(extra)
        if delta is not None:
            deltas.append(delta)
            if at != baseline_index:
                peer_deltas.append(delta)
        last_at = next(
            (i for i in range(len(line["values"]) - 1, -1, -1) if line["values"][i] is not None),
            None,
        )
        if last_at is not None and at != baseline_index:
            val = line["values"][last_at]
            latest_peers.append(
                Extreme(label=line["name"], value=val, shown=line["shown"][last_at] or str(val))
            )
    out = LineInsights(series_deltas=deltas)
    if len(latest_peers) >= 2:
        out.highest_latest = max(latest_peers, key=lambda item: item.value)
        out.lowest_latest = min(latest_peers, key=lambda item: item.value)
        gap = out.highest_latest.value - out.lowest_latest.value
        numbers.append(gap)
        if out.lowest_latest.value > 0:
            numbers.append(out.highest_latest.value / out.lowest_latest.value)
    movers = [item for item in peer_deltas if item.direction != "flat"]
    if movers:
        out.largest_move = max(movers, key=lambda item: abs(item.delta))
    return out, numbers


def _matches_allowed(token: str, allowed_numbers: list[float], exact_tokens: set[str]) -> bool:
    if token in exact_tokens:
        return True
    cleaned = token.replace(",", "")
    value = float(cleaned)
    decimals = len(cleaned.split(".")[1]) if "." in cleaned else 0
    tolerance = (0.55 if decimals == 0 else (10**-decimals) * 0.55) + 1e-9
    return any(abs(value - abs(candidate)) <= tolerance for candidate in allowed_numbers)


def verify_headline(
    headline: str | None,
    allowed_texts: list[str],
    allowed_numbers: list[float],
    allowed_counts: list[int] | None = None,
) -> str | None:
    """The headline if every number in it matches bound or computed evidence, or None."""
    if not headline:
        return None
    text = " ".join(headline.split()).strip()
    if not text or len(text) > HEADLINE_CHARS or DISALLOWED_HEADLINE.search(text):
        return None
    exact_tokens = {
        match.group(0) for source in allowed_texts if source for match in NUMBER.finditer(source)
    }
    candidates = [*allowed_numbers, *(float(n) for n in (allowed_counts or []))]
    for match in NUMBER.finditer(text):
        if not _matches_allowed(match.group(0), candidates, exact_tokens):
            return None
    return text
