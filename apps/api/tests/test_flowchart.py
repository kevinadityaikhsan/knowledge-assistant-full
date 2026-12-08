"""A decision as a graph: checked against its rules, then sent to the web client to lay out."""

import pytest
from test_surfaces import CATALOG

from knowledge_assistant.visualizations import flowchart, surfaces, visual_agent
from knowledge_assistant.visualizations.flowchart import Edge, Flowchart, Node
from knowledge_assistant.visualizations.surfaces import SurfaceRefused


def chart(nodes: list[tuple], edges: list[tuple]) -> Flowchart:
    return Flowchart(
        title="When to report",
        nodes=[Node(id=i, kind=k, label=label) for i, k, label in nodes],
        edges=[Edge(origin=a, target=b, label=label) for a, b, label in edges],
    )


# Its "No" branch from the first question skips a rank, past the second question's box.
REPORTING = chart(
    [
        ("accident", "start", "An accident happens at work"),
        ("work", "decision", "Was it related to the work, its equipment or the premises?"),
        ("injury", "decision", "Did it cause a death, a specified injury or over seven days off?"),
        ("report", "outcome", "Report it online, or by phone for a death"),
        ("none", "outcome", "No report is needed"),
    ],
    [
        ("accident", "work", ""),
        ("work", "injury", "Yes"),
        ("work", "none", "No"),
        ("injury", "report", "Yes"),
        ("injury", "none", "No"),
    ],
)


def test_a_decision_becomes_a_flowchart_of_its_graph_under_its_title() -> None:
    assert flowchart.faults(REPORTING) == []
    operations = flowchart.surface(REPORTING, "reporting")
    allowed = surfaces.allowed_numbers({}, ["over seven days off"])
    root, title, drawing = surfaces.components(surfaces.checked(operations, CATALOG, {}, allowed))
    assert root["children"] == ["title", "flow"] and title["text"] == "When to report"
    assert drawing["component"] == "Flowchart" and drawing["label"] == "When to report"
    assert drawing["nodes"] == [node.model_dump() for node in REPORTING.nodes]
    assert drawing["edges"] == [edge.model_dump() for edge in REPORTING.edges]


def test_a_flowchart_written_by_hand_in_render_ui_is_refused() -> None:
    operations = flowchart.surface(REPORTING, "reporting")
    call = {"name": "render_ui", "args": {"operations": operations}, "id": "c"}
    ui = {"catalog": CATALOG}
    with pytest.raises(SurfaceRefused, match="draw_flowchart"):
        visual_agent._operations(call, ui, {}, set())


@pytest.mark.parametrize(
    ("nodes", "edges", "fault"),
    [
        ([("a", "start", "A"), ("b", "start", "B")], [("a", "b", "")], "exactly one start"),
        (
            [("a", "start", "A"), ("q", "decision", "Q?"), ("x", "outcome", "X")],
            [("a", "q", ""), ("q", "x", "Yes")],
            "two or more branches",
        ),
        (
            [("a", "start", "A"), ("x", "outcome", "X"), ("y", "outcome", "Y")],
            [("a", "x", ""), ("x", "y", "")],
            "an outcome ends the flow",
        ),
        (
            [("a", "start", "A"), ("b", "step", "B"), ("c", "step", "C")],
            [("a", "b", ""), ("b", "c", ""), ("c", "b", "")],
            "without loops",
        ),
        (
            [("a", "start", "A"), ("x", "outcome", "X"), ("y", "outcome", "Y")],
            [("a", "x", "")],
            "Connect y",
        ),
        (
            [("a", "start", "A"), ("q", "decision", "Q?")]
            + [(f"o{n}", "outcome", f"O{n}") for n in range(4)],
            [("a", "q", "")] + [("q", f"o{n}", f"B{n}") for n in range(4)],
            "at most 3 boxes side by side",
        ),
    ],
    ids=["two starts", "one branch", "outcome leads on", "loop", "unreached", "too wide"],
)
def test_a_graph_that_is_not_one_readable_flow_is_refused_with_its_reason(
    nodes: list, edges: list, fault: str
) -> None:
    graph = chart(nodes, edges)
    assert any(fault in problem for problem in flowchart.faults(graph))
    with pytest.raises(SurfaceRefused, match=fault):
        flowchart.surface(graph, "s")


def test_a_flowchart_refusal_names_every_field_out_of_bounds() -> None:
    args = {
        "title": "Flow",
        "nodes": [
            {"id": "a", "kind": "start", "label": "A"},
            {"id": "x", "kind": "result", "label": "X"},
            {"id": "y", "kind": "end", "label": "Y"},
        ],
        "edges": [{"origin": "a", "target": "x"}],
    }
    call = {"name": visual_agent.FLOWCHART_TOOL, "args": args, "id": "c"}
    with pytest.raises(SurfaceRefused) as refused:
        visual_agent._operations(call, {}, {}, set())
    assert "nodes.1.kind" in str(refused.value) and "nodes.2.kind" in str(refused.value)
