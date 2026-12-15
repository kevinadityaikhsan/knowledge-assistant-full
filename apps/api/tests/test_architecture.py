"""Package boundaries, with routers at the edge, no cycles and no private cross-imports."""

import ast
from collections import defaultdict
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "knowledge_assistant"
ROOT = "knowledge_assistant"


def modules() -> dict[str, ast.Module]:
    found = {}
    for path in PACKAGE.rglob("*.py"):
        name = ".".join((ROOT, *path.relative_to(PACKAGE).with_suffix("").parts))
        found[name.removesuffix(".__init__")] = ast.parse(path.read_text(encoding="utf-8"))
    return found


def imports(tree: ast.Module) -> list[tuple[str, list[str]]]:
    """Each import as (module, names), with `import a.b.c` read as `from a.b import c`."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(ROOT):
            found.append((node.module, [alias.name for alias in node.names]))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith(f"{ROOT}."):
                    parent, _, leaf = alias.name.rpartition(".")
                    found.append((parent, [leaf]))
    return found


def is_router(tree: ast.Module) -> bool:
    """A module that declares HTTP routes: it assigns an APIRouter."""
    return any(
        isinstance(node, ast.Assign | ast.AnnAssign)
        and isinstance(node.value, ast.Call)
        and "APIRouter"
        in (getattr(node.value.func, "id", None), getattr(node.value.func, "attr", None))
        for node in tree.body
    )


def package(module: str) -> str:
    """The first level below knowledge_assistant: a subpackage, or a top-level module."""
    return module.split(".")[1] if len(module.split(".")) > 1 else module


def resolve(module: str, name: str, known: dict[str, ast.Module]) -> str:
    """`from a.b import c` names module a.b.c when c is a module, otherwise a.b."""
    return f"{module}.{name}" if f"{module}.{name}" in known else module


ENTRYPOINTS = {"main", "worker"}
MAX_LINES = 600
README = Path(__file__).resolve().parents[3] / "README.md"


def test_every_module_states_its_one_job_and_stays_readable() -> None:
    offenders = [
        path.relative_to(PACKAGE).as_posix()
        for path in PACKAGE.rglob("*.py")
        if path.name != "__init__.py"
        for text in [path.read_text(encoding="utf-8")]
        if len(text.splitlines()) > MAX_LINES or not ast.get_docstring(ast.parse(text))
    ]
    assert offenders == []


def test_the_readme_maps_every_package() -> None:
    text = README.read_text(encoding="utf-8")
    packages = [path.parent.name for path in PACKAGE.glob("*/__init__.py")]
    assert packages and [name for name in packages if f"`{name}/`" not in text] == []


def test_only_entrypoints_import_routers() -> None:
    known = modules()
    routers = {name for name, tree in known.items() if is_router(tree)}
    offenders = [
        f"{name} imports {target}"
        for name, tree in known.items()
        if package(name) not in ENTRYPOINTS
        for module, names in imports(tree)
        for target in {resolve(module, item, known) for item in names}
        if target in routers and target != name
    ]
    assert offenders == []


def package_edges(known: dict[str, ast.Module]) -> dict[str, set[str]]:
    """Which packages each package imports, through its modules other than routers."""
    routers = {name for name, tree in known.items() if is_router(tree)}
    edges: dict[str, set[str]] = defaultdict(set)
    for name, tree in known.items():
        source = package(name)
        if name in routers or source in ENTRYPOINTS:
            continue
        targets = {
            resolve(module, item, known) for module, names in imports(tree) for item in names
        }
        edges[source] |= {package(target) for target in targets} - {source}
    return edges


def cycles(edges: dict[str, set[str]]) -> list[str]:
    """Each cycle once, from its first package in alphabetical order."""
    found = []
    for start in sorted(edges):
        stack = [(start, [start])]
        while stack:
            node, trail = stack.pop()
            for target in sorted(edges.get(node, ())):
                if target == start:
                    found.append(" -> ".join([*trail, start]))
                elif target not in trail and target > start:
                    stack.append((target, [*trail, target]))
    return found


def test_packages_below_the_routers_form_no_cycle() -> None:
    assert cycles(package_edges(modules())) == []


def test_no_module_imports_another_packages_private_names() -> None:
    known = modules()
    offenders = [
        f"{name} imports {module}.{item}"
        for name, tree in known.items()
        for module, names in imports(tree)
        for item in names
        if item.startswith("_") and package(module) != package(name)
    ]
    assert offenders == []


def test_neo4j_is_called_only_in_the_forms_its_driver_retries() -> None:
    direct = {
        f"{name}:{node.lineno}"
        for name, tree in modules().items()
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr == "run"
        and getattr(node.value, "id", None) == "session"
    }
    assert not direct, f"Use rows() or session.execute_write(): {direct}"


def test_the_checks_read_every_import_form() -> None:
    tree = ast.parse("import knowledge_assistant.chat.router\nrouter = fastapi.APIRouter()")
    assert imports(tree) == [("knowledge_assistant.chat", ["router"])]
    assert is_router(tree)
