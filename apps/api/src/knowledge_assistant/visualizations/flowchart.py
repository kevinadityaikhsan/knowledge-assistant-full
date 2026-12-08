"""A decision the visual agent describes as a graph, checked here and laid out by the web client."""

from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, Field

from knowledge_assistant.visualizations.surfaces import SurfaceRefused

MAX_NODES = 10
# Boxes side by side in one rank, each still wide enough on a phone for a few words a line.
MAX_ACROSS = 3


class Node(BaseModel):
    """One box of the flowchart."""

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    kind: Literal["start", "step", "decision", "outcome"] = Field(
        description="start: where the flow begins. step: an action that leads to one next box. "
        "decision: a question whose labelled branches lead on. "
        "outcome: a result the flow ends at, which no edge leaves."
    )
    label: str = Field(min_length=1, description="A short phrase from the passages.")


class Edge(BaseModel):
    """A connector from one box to the next, labelled where it leaves a decision."""

    origin: str = Field(description="The id of the box it leaves.")
    target: str = Field(description="The id of the box it reaches.")
    label: str = Field(default="", description="The branch, such as Yes or No.")


class Flowchart(BaseModel):
    """A decision: where it starts, the questions it asks, and the outcomes it reaches."""

    title: str = Field(min_length=1)
    nodes: list[Node] = Field(min_length=2, max_length=MAX_NODES)
    edges: list[Edge] = Field(min_length=1, max_length=2 * MAX_NODES)


def faults(chart: Flowchart) -> list[str]:
    """What keeps the graph from being one readable flow, for the visual agent to correct."""
    ids = [node.id for node in chart.nodes]
    kinds = {node.id: node.kind for node in chart.nodes}
    found = [f"The id {i} names two boxes." for i in sorted({i for i in ids if ids.count(i) > 1})]
    found += [
        f"An edge names a box that does not exist: {name}."
        for edge in chart.edges
        for name in (edge.origin, edge.target)
        if name not in kinds
    ]
    if found:
        return found
    out, into = _links(chart)
    starts = [i for i in ids if kinds[i] == "start"]
    if len(starts) != 1 or into[starts[0]]:
        found.append("Give the flow exactly one start box, which no edge reaches.")
    for i in ids:
        if kinds[i] == "decision":
            labels = [edge.label.strip().lower() for edge in out[i]]
            if len(labels) < 2 or not all(labels) or len(set(labels)) != len(labels):
                found.append(f"Give the decision {i} two or more branches, each labelled apart.")
        elif kinds[i] == "outcome" and out[i]:
            found.append(
                f"The outcome {i} has an edge leaving it, but an outcome ends the flow: "
                f"make {i} a step if the flow goes on, or remove that edge."
            )
        elif kinds[i] != "outcome" and len(out[i]) != 1:
            found.append(f"Lead the {kinds[i]} {i} to exactly one next box.")
    return found or _shape_faults(chart, starts[0])


def _links(chart: Flowchart) -> tuple[dict, dict]:
    out, into = defaultdict(list), defaultdict(list)
    for edge in chart.edges:
        out[edge.origin].append(edge)
        into[edge.target].append(edge)
    return out, into


def _shape_faults(chart: Flowchart, start: str) -> list[str]:
    """A flow every box of which the start reaches, without loops, a few boxes across."""
    try:
        ranks = _ranks(chart, start)
    except ValueError:
        return ["Draw the decision without loops, as each box leads further down."]
    unreached = [node.id for node in chart.nodes if node.id not in ranks]
    if unreached:
        return [f"Connect {', '.join(unreached)} to the flow from its start."]
    if not any(node.kind == "outcome" for node in chart.nodes):
        return ["End the flow at one or more outcome boxes."]
    across = defaultdict(int)
    for rank in ranks.values():
        across[rank] += 1
    if max(across.values()) > MAX_ACROSS:
        return [f"Keep at most {MAX_ACROSS} boxes side by side: merge outcomes or steps."]
    return []


def _ranks(chart: Flowchart, start: str) -> dict[str, int]:
    """Each box's rank, the longest path to it from the start, or ValueError for a loop."""
    out, _ = _links(chart)
    ranks, state = {}, {}

    def visit(node: str, depth: int, path: set[str]) -> None:
        if node in path:
            raise ValueError("loop")
        if ranks.get(node, -1) >= depth and node in state:
            return
        ranks[node] = max(ranks.get(node, 0), depth)
        state[node] = True
        for edge in out[node]:
            visit(edge.target, depth + 1, path | {node})

    visit(start, 0, set())
    return ranks


def surface(chart: Flowchart, surface_id: str) -> list[dict]:
    """The A2UI operations of a surface holding the flowchart's title and its graph."""
    problems = faults(chart)
    if problems:
        raise SurfaceRefused(" ".join(problems))
    title = {"id": "title", "component": "Title", "text": chart.title, "size": "md"}
    graph = chart.model_dump(include={"nodes", "edges"})
    drawing = {"id": "flow", "component": "Flowchart", "label": chart.title, **graph}
    root = {"id": "root", "component": "Column", "children": ["title", "flow"]}
    create = {"surfaceId": surface_id, "components": [root, title, drawing]}
    return [{"version": "1.0", "createSurface": create}]
