"""Situations walked through a flowchart, with Jev choosing each branch and naming the outcome."""

import asyncio

from knowledge_assistant.decisions import decide

# A flowchart holds at most 10 boxes, so a longer walk has met a loop.
MAX_STEPS = 12

BRANCH = {
    "type": "choice",
    "instructions": (
        "A reader in the situation is following a flowchart. passed lists the boxes they have "
        "passed with the answers they gave, and box is the question they now face. Which answer "
        "to that question is true of the situation?"
    ),
}
# Each branch is offered as an answer to its box, never by where it leads.
OPTION = "The answer to '{box}' is: {label}"
OUTCOME = {
    "type": "choice",
    "instructions": (
        "A reader in the situation followed the flowchart to its end. Which expected outcome says "
        "what the boxes in reached, from their last branch to the end, tell them? Choose the last "
        "option when no expected outcome says it."
    ),
}
NONE = "None of these: the reached boxes say something else."


async def choose(question: dict, state: dict, options: list[str]) -> int:
    """The index of the option Jev chooses."""
    criteria = {f"option_{n}": text for n, text in enumerate(options, 1)}
    result = await decide.ainvoke(
        {
            "model": "decide",
            "state": state,
            "questions": {"answer": {**question, "criteria": criteria}},
        }
    )
    return int(result.answers["answer"].choice.removeprefix("option_")) - 1


async def walk(graph: dict, situation: str) -> list[str]:
    """The ids of the boxes a reader in the situation passes, from the start to where they stop."""
    boxes = {node["id"]: node for node in graph["nodes"]}
    leaving: dict[str, list[dict]] = {}
    for edge in graph["edges"]:
        leaving.setdefault(edge["origin"], []).append(edge)
    start = next(node["id"] for node in graph["nodes"] if node["kind"] == "start")
    path, passed = [start], [boxes[start]["label"]]
    while len(path) <= MAX_STEPS and (edges := leaving.get(path[-1])):
        if len(edges) > 1:
            # The drawing's title is left out, as Jev answers its question instead of the box's.
            box = boxes[path[-1]]["label"]
            options = [OPTION.format(box=box, label=edge["label"]) for edge in edges]
            state = {"situation": situation, "passed": passed[:-1], "box": box}
            edge = edges[await choose(BRANCH, state, options)]
            passed[-1] = f"{box} {edge['label']}"
            edges = [edge]
        path.append(edges[0]["target"])
        passed.append(boxes[path[-1]]["label"])
    return path


async def routed(written: dict, drawn: dict, route: dict) -> dict:
    """Whether a situation, walked through the drawn flowchart, ends at its written outcome."""
    path = await walk(drawn, route["situation"])
    boxes = {node["id"]: node for node in drawn["nodes"]}
    reached = boxes[path[-1]]
    outcomes = [node for node in written["nodes"] if node["kind"] == "outcome"]
    found = None
    if reached["kind"] == "outcome":
        branches = ("start", "decision")
        since = max(n for n, node in enumerate(path) if boxes[node]["kind"] in branches)
        state = {
            "situation": route["situation"],
            "reached": [boxes[node]["label"] for node in path[since + 1 :]],
        }
        options = [node["label"] for node in outcomes] + [NONE]
        index = await choose(OUTCOME, state, options)
        found = outcomes[index]["id"] if index < len(outcomes) else None
    return {
        "situation": route["situation"],
        "expected": route["outcome"],
        "found": found,
        "path": [boxes[node]["label"] for node in path],
        "ok": found == route["outcome"],
    }


async def scored(written: dict, drawn: dict, routes: list[dict]) -> list[dict]:
    """Each route of a case walked through the drawn flowchart."""
    return list(await asyncio.gather(*(routed(written, drawn, route) for route in routes)))
