"""Offline checks of how the visual answer scorer reads an answer against its case."""

import asyncio
import json
import unittest
from unittest import mock

import routes
from check_visual_answers import CASES, flowchart, scored
from knowledge_assistant.visualizations.flowchart import Flowchart, faults, surface

CASE = {
    "expect": {
        "visual": True,
        "form": "bar",
        "items": ["Special schools"],
        "order": "largest first",
    }
}
GRAPH = {
    "title": "Reporting",
    "nodes": [
        {"id": "s", "kind": "start", "label": "Injury"},
        {"id": "w", "kind": "step", "label": "Write it down"},
        {"id": "q", "kind": "decision", "label": "Off for more than 7 days?"},
        {"id": "r", "kind": "outcome", "label": "Report it"},
        {"id": "n", "kind": "outcome", "label": "No report"},
    ],
    "edges": [
        {"origin": "s", "target": "w", "label": ""},
        {"origin": "w", "target": "q", "label": ""},
        {"origin": "q", "target": "r", "label": "Yes"},
        {"origin": "q", "target": "n", "label": "No"},
    ],
}


async def chosen(question: dict, state: dict, options: list[str]) -> int:
    """Jev's choice as a reader would make it: the branch the situation names, or the outcome."""
    if question is routes.BRANCH:
        wanted = "Yes" if "ten days" in state["situation"] else "No"
        return next(n for n, option in enumerate(options) if option.endswith(wanted))
    told = state["reached"][-1]
    return options.index(told) if told in options else options.index(routes.NONE)


class ScoreTests(unittest.TestCase):
    def test_an_answer_without_the_expected_visual_fails_its_form_items_and_order(self) -> None:
        found = {"visualization": None, "before": "Special schools lead. ", "after": ""}
        score = scored(CASE, found)
        self.assertFalse(score["visual_ok"])
        self.assertFalse(score["form_ok"])
        self.assertFalse(score["order_ok"])
        self.assertEqual(score["items_missing"], ["Special schools"])

    def test_an_answer_that_rightly_shows_nothing_passes_its_form(self) -> None:
        case = {"expect": {"visual": False}}
        score = scored(case, {"visualization": None, "before": "No.", "after": ""})
        self.assertTrue(score["visual_ok"] and score["form_ok"] and score["order_ok"])


class RouteTests(unittest.TestCase):
    def test_a_drawn_flowchart_gives_back_the_graph_it_holds(self) -> None:
        operations = surface(Flowchart.model_validate(GRAPH), "s")
        self.assertEqual(flowchart(operations), GRAPH)

    def test_a_situation_passes_steps_and_takes_the_branch_it_meets(self) -> None:
        route = {"situation": "Off for ten days", "outcome": "r"}
        with mock.patch.object(routes, "choose", chosen):
            found = asyncio.run(routes.routed(GRAPH, GRAPH, route))
        self.assertEqual(
            found["path"], ["Injury", "Write it down", "Off for more than 7 days?", "Report it"]
        )
        self.assertTrue(found["ok"])

    def test_a_drawing_that_sends_a_situation_elsewhere_or_stops_short_fails_it(self) -> None:
        swapped = json.loads(json.dumps(GRAPH))
        swapped["edges"][2]["target"], swapped["edges"][3]["target"] = "n", "r"
        route = {"situation": "Off for ten days", "outcome": "r"}
        with mock.patch.object(routes, "choose", chosen):
            self.assertFalse(asyncio.run(routes.routed(GRAPH, swapped, route))["ok"])
            short = {**GRAPH, "edges": GRAPH["edges"][:1]}
            found = asyncio.run(routes.routed(GRAPH, short, route))
        self.assertEqual((found["found"], found["ok"]), (None, False))

    def test_a_branch_is_offered_as_an_answer_to_its_box_after_the_boxes_passed(self) -> None:
        offered, states = [], []

        async def recorded(question: dict, state: dict, options: list[str]) -> int:
            if question is routes.BRANCH:
                offered.append(options)
                states.append(state)
            return await chosen(question, state, options)

        route = {"situation": "Off for ten days", "outcome": "r"}
        with mock.patch.object(routes, "choose", recorded):
            asyncio.run(routes.routed(GRAPH, GRAPH, route))
        asked = "The answer to 'Off for more than 7 days?' is: "
        self.assertEqual(offered, [[asked + "Yes", asked + "No"]])
        passed = ["Injury", "Write it down"]
        self.assertEqual(states[0]["passed"], passed)
        self.assertNotIn("flowchart", states[0])

    def test_an_outcome_that_says_none_of_the_expected_ones_is_found_as_none(self) -> None:
        other = json.loads(json.dumps(GRAPH))
        other["nodes"][3]["label"] = "Call the police"
        route = {"situation": "Off for ten days", "outcome": "r"}
        with mock.patch.object(routes, "choose", chosen):
            found = asyncio.run(routes.routed(GRAPH, other, route))
        self.assertEqual((found["found"], found["ok"]), (None, False))

    def test_each_written_flowchart_is_valid_and_routes_to_its_own_outcomes(self) -> None:
        cases = json.loads(CASES.read_text(encoding="utf-8"))["flowcharts"]
        for case in cases:
            graph = Flowchart.model_validate(case["graph"])
            outcomes = {node.id for node in graph.nodes if node.kind == "outcome"}
            self.assertEqual(faults(graph), [], case["id"])
            self.assertTrue({route["outcome"] for route in case["routes"]} <= outcomes, case["id"])


if __name__ == "__main__":
    unittest.main()
