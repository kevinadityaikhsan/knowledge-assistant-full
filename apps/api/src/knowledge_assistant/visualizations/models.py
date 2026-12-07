"""Saved visual answers as the API returns them."""

from typing import Any, Literal

from pydantic import BaseModel


class ActivityOut(BaseModel):
    """A saved view activity: one checked generative UI surface."""

    id: str
    role: Literal["activity"]
    activityType: Literal["generative-ui-surface"]
    content: dict[str, Any]


class VisualizationOut(BaseModel):
    """A saved view, whose activities are withheld while it is read-only."""

    id: str
    title: str
    activities: list[ActivityOut]
    read_only: bool
    updated_at: str
    citations: list[dict[str, Any]]
    # The answer's source numbers the visual draws on, which join the answer's source list.
    sources: list[int] = []
