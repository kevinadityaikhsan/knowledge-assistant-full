"""The answer model's visual tools, with how each reaches the browser."""

from dataclasses import dataclass
from typing import Literal

from knowledge_assistant.visualizations.figures import BAR_GUIDANCE, BAR_TOOL, FIGURE_TYPE
from knowledge_assistant.visualizations.models import UI_TOOL


@dataclass(frozen=True)
class Capability:
    tool: dict
    # A snapshot tool runs on the server, and a stream tool's call goes to the browser.
    delivery: Literal["snapshot", "stream"]
    activity_type: str
    guidance: str


SANDBOX = Capability(UI_TOOL, "stream", "open-generative-ui", "")
BAR = Capability(BAR_TOOL, "snapshot", FIGURE_TYPE, BAR_GUIDANCE)


def figures_eligible(state: dict, visual_intent: bool) -> bool:
    """Whether the run can offer the bar figure: the client draws it and a typed result exists."""
    return (
        visual_intent
        and FIGURE_TYPE in state.get("renderers", [])
        and bool(state.get("query_results"))
    )
