"""The data a surface's components bind, and what they bind that would show nothing."""

import re
from collections.abc import Callable, Iterator

# A value a formatString template binds, as in "${/q1_table/0/rate}%", whose path states no number.
TEMPLATE = re.compile(r"(?<!\\)\$\{([^}]*)\}")
# A template's path as CopilotKit reads it, up to a space or a mark, alone or as an argument.
PATH = re.compile(r"""(?:^|:)\s*(/[^\s,():'"]*)""")


def values(node: object) -> Iterator[object]:
    """Every value inside a prop, nested lists and objects included."""
    yield node
    if isinstance(node, dict):
        for value in node.values():
            yield from values(value)
    elif isinstance(node, list):
        for value in node:
            yield from values(value)


def bound(value: object) -> bool:
    return isinstance(value, dict) and "@path" in value


def paths(node: object) -> Iterator[str]:
    """Every path a component binds, alone or inside a template."""
    for value in values(node):
        if bound(value):
            yield str(value["@path"])
        elif isinstance(value, str):
            for inner in TEMPLATE.findall(value):
                named = re.fullmatch(r"[A-Za-z_]\w*", inner.strip())
                yield from [named[0]] if named else PATH.findall(inner)


def _repeats(node: dict) -> list[dict]:
    """The component a node repeats over the rows at a path."""
    found = [v for v in values(node) if isinstance(v, dict)]
    return [v for v in found if "componentId" in v and isinstance(v.get("path"), str)]


def roots(nodes: list[dict]) -> set[str]:
    """The top-level data model keys the surface binds or repeats a template over."""
    found = [path for node in nodes for path in paths(node)]
    found += [item["path"] for node in nodes for item in _repeats(node)]
    return {path[1:].split("/")[0] for path in found if path.startswith("/")}


def _held(model: dict, path: str) -> object:
    """What the data model holds at a path, None where it holds nothing."""
    found: object = model
    for part in path[1:].split("/"):
        name = part.replace("~1", "/").replace("~0", "~")
        if isinstance(found, dict):
            found = found.get(name)
        elif isinstance(found, list) and name.isdigit() and int(name) < len(found):
            found = found[int(name)]
        else:
            return None
    return found


def _under(node_id: str, nodes: list[dict], children: Callable[[dict], list[str]]) -> list[dict]:
    """A component and every one below it."""
    by_id = {node["id"]: node for node in nodes}
    waiting, seen = [node_id], set()
    while waiting:
        at = waiting.pop()
        if at in by_id and at not in seen:
            seen.add(at)
            waiting += children(by_id[at])
    return [by_id[at] for at in seen]


def blank(nodes: list[dict], model: dict, children: Callable[[dict], list[str]]) -> list[str]:
    """The paths into the queries' data at which a reader would see nothing."""
    found = [
        path
        for node in nodes
        for path in paths(node)
        if path.startswith("/") and path[1:].split("/")[0] in model
        if _held(model, path) in (None, "")
    ]
    for item in (item for node in nodes for item in _repeats(node)):
        rows = _held(model, item["path"])
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            continue
        for node in _under(item["componentId"], nodes, children):
            named = [p for p in paths(node) if p and not p.startswith("/")]
            found += [p for p in named if p.split("/")[0] not in rows[0]]
    return sorted(set(found))
