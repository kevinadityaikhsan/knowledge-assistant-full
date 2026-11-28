"""Bounds for visual snapshots, agent-authored diagram code and persisted local control state."""

import json
import math
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

VISUAL_TYPE = "knowledge-figure"
MAX_VISUAL_BYTES = 64_000


class FigureRefused(Exception):
    """A visual call the evidence cannot support, with the reason returned to the model."""


class UiCode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    initial_height: int = Field(default=360, alias="initialHeight", ge=120, le=12_000)
    placeholder_messages: list[str] = Field(
        default_factory=list, alias="placeholderMessages", max_length=10
    )
    css: str = Field(default="", max_length=30_000)
    html: str = Field(min_length=1, max_length=80_000)
    js_functions: str = Field(default="", alias="jsFunctions", max_length=60_000)
    js_expressions: list[str] = Field(default_factory=list, alias="jsExpressions", max_length=30)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if len(self.model_dump_json()) > 128_000:
            raise ValueError("The interactive diagram exceeds its code limit.")
        if not self.html.strip():
            raise ValueError("The interactive diagram needs visible markup.")
        return self


# The sandboxed diagram tool the answer model may call and the web app renders.
UI_TOOL = {
    "name": "generateSandboxedUi",
    "description": (
        "Render a custom diagram, process flowchart, branching rule tree, role/hierarchy map or "
        "interactive calculator in the host's network-isolated sandbox. Never use this for bar "
        "charts, line charts, tables, overviews or policy clause matrices (use Visualize or "
        "CompareClauses for those). Write fields in order: initialHeight, placeholderMessages, "
        "css, html, jsFunctions, jsExpressions."
    ),
    "parameters": UiCode.model_json_schema(by_alias=True),
}


class ControlState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: dict[str, str | float | bool | None]

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if (
            len(self.state) > 40
            or len(json.dumps(self.state)) > 8000
            or any(
                len(key) > 100 or "\x00" in key or key in {"__proto__", "constructor", "prototype"}
                for key in self.state
            )
            or any(
                isinstance(value, float) and not math.isfinite(value)
                for value in self.state.values()
            )
        ):
            raise ValueError("Control state must contain small finite scalar values.")
        return self


class ActivityOut(BaseModel):
    """A saved view activity: a sandbox diagram or a server-verified visual."""

    id: str
    role: Literal["activity"]
    activityType: Literal["open-generative-ui", "knowledge-figure"]
    content: dict[str, Any]


class VisualizationOut(BaseModel):
    """A saved view, whose activities are withheld while it is read-only."""

    id: str
    title: str
    activities: list[ActivityOut]
    read_only: bool
    view: dict[str, Any]
    revision: int
    updated_at: str
    citations: list[dict[str, Any]]
