"""The answer model's visual tools, with how each reaches the browser."""

from dataclasses import dataclass
from typing import Literal

from knowledge_assistant.visualizations.dashboard import (
    DASHBOARD_CALL_CHARS,
    DASHBOARD_GUIDANCE,
    DASHBOARD_TOOL,
)
from knowledge_assistant.visualizations.figures import (
    ADJUST_GUIDANCE,
    ADJUST_TOOL,
    BAR_GUIDANCE,
    BAR_TOOL,
    FIGURE_TYPE,
    LINE_GUIDANCE,
    LINE_TOOL,
    MAX_CALL_CHARS,
    TABLE_GUIDANCE,
    TABLE_TOOL,
)
from knowledge_assistant.visualizations.matrix import (
    MATRIX_CALL_CHARS,
    MATRIX_GUIDANCE,
    MATRIX_TOOL,
)
from knowledge_assistant.visualizations.models import UI_TOOL


@dataclass(frozen=True)
class Capability:
    tool: dict
    # A snapshot tool runs on the server, and a stream tool's call goes to the browser.
    delivery: Literal["snapshot", "stream"]
    activity_type: str
    guidance: str
    # The figure kind a snapshot tool draws.
    kind: str = "bar"
    # The longest arguments a call may stream.
    max_chars: int = MAX_CALL_CHARS


SANDBOX = Capability(UI_TOOL, "stream", "open-generative-ui", "", max_chars=128_000)
BAR = Capability(BAR_TOOL, "snapshot", FIGURE_TYPE, BAR_GUIDANCE)
ADJUST = Capability(ADJUST_TOOL, "snapshot", FIGURE_TYPE, ADJUST_GUIDANCE)
LINE = Capability(LINE_TOOL, "snapshot", FIGURE_TYPE, LINE_GUIDANCE, "line")
TABLE = Capability(TABLE_TOOL, "snapshot", FIGURE_TYPE, TABLE_GUIDANCE, "table")
MATRIX = Capability(
    MATRIX_TOOL, "snapshot", FIGURE_TYPE, MATRIX_GUIDANCE, "matrix", MATRIX_CALL_CHARS
)
DASHBOARD = Capability(
    DASHBOARD_TOOL, "snapshot", FIGURE_TYPE, DASHBOARD_GUIDANCE, "dashboard", DASHBOARD_CALL_CHARS
)


def _draws(state: dict) -> bool:
    return FIGURE_TYPE in state.get("renderers", [])


def _value_columns(result: dict) -> int:
    return sum(column["kind"] == "value" for column in result["columns"])


def _has_multiple_values(state: dict) -> bool:
    return any(
        len(result["rows"]) > 1 or _value_columns(result) > 1
        for result in state.get("query_results", {}).values()
    )


def figures_eligible(state: dict) -> bool:
    """Whether the run can offer charts: the client draws figures and a result compares values."""
    return _draws(state) and _has_multiple_values(state)


def line_eligible(state: dict) -> bool:
    """Whether a typed result has the two or more value columns a line needs as its periods."""
    return any(_value_columns(result) > 1 for result in state.get("query_results", {}).values())


def table_eligible(state: dict) -> bool:
    """Whether a typed result holds more than a single value for a table to list."""
    return _draws(state) and _has_multiple_values(state)


def dashboard_eligible(state: dict) -> bool:
    """Whether the run can compose a server-bound dashboard from typed spreadsheet results."""
    return _draws(state) and _has_multiple_values(state)


def matrix_eligible(state: dict) -> bool:
    """Whether the run can offer the policy matrix: the client draws it and a passage exists."""
    return _draws(state) and any(
        not source.get("worksheet") and source.get("text") for source in state.get("sources", [])
    )


def selected_figure(state: dict) -> dict | None:
    """The ready bar figure a presentation edit adjusts, or None when the edit has none."""
    previous = state.get("visualization_context")
    if (
        not state.get("visualization_target")
        or not previous
        or state["analysis"].visualization_data_change
        or FIGURE_TYPE not in state.get("renderers", [])
    ):
        return None
    return next(
        (
            item
            for item in previous["visualization"].get("activities", [])
            if item["activityType"] == FIGURE_TYPE
            and item["content"].get("status") == "ready"
            and item["content"].get("kind") == "bar"
        ),
        None,
    )
