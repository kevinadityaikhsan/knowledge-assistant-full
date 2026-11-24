# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Fails when a tracked comment or docstring is longer than one sentence, line or semicolon-free."""

import ast
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFINITIONS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
# A sentence ends at a full stop, question or exclamation mark before a space and a capital.
SENTENCE_END = re.compile(r"[.!?](?=\s+[A-Z(\"`])")
BLOCK = re.compile(r"^[ \t]*/\*\*?(.*?)\*/", re.S | re.M)
# Comments that are machine-read rather than prose.
DIRECTIVES = ("noqa", "type:", "pragma", "/// script", "///", "requires-python", "dependencies")


def problems(text: str, lines: int) -> list:
    found = []
    flat = " ".join(text.split())
    if SENTENCE_END.search(flat):
        found.append("more than one sentence")
    if ";" in flat:
        found.append("a semicolon")
    if lines > 1:
        found.append("more than one line")
    return found


def python_items(source: str) -> list:
    items = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, DEFINITIONS):
            doc = ast.get_docstring(node, clean=True)
            if doc:
                first = node.body[0]
                items.append((first.lineno, doc, first.end_lineno - first.lineno + 1, False))
    script = False
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT:
            continue
        text = token.string[1:].strip()
        if text == "/// script":
            script = True
        elif text == "///":
            script = False
        elif text and not script and not text.startswith(DIRECTIVES):
            items.append((token.start[0], text, 1, True))
    return _joined(items)


def script_items(source: str) -> list:
    items = []
    for match in BLOCK.finditer(source):
        text = " ".join(part.strip(" *") for part in match.group(1).splitlines()).strip()
        start = source[: match.start()].count("\n") + 1
        items.append((start, text, match.group(0).strip().count("\n") + 1, False))
    for number, raw in enumerate(source.splitlines(), 1):
        stripped = raw.strip()
        if stripped.startswith("//") and not stripped.startswith("///"):
            items.append((number, stripped[2:].strip(), 1, True))
    return _joined(items)


def _joined(items: list) -> list:
    """Line comments on consecutive lines read as one comment."""
    merged: list = []
    for line, text, lines, joins in sorted(items, key=lambda item: item[0]):
        last = merged[-1] if merged else None
        if last and joins and last[3] and last[0] + last[2] == line:
            merged[-1] = (last[0], last[1] + " " + text, last[2] + 1, True)
        else:
            merged.append((line, text, lines, joins))
    return [(line, text, lines) for line, text, lines, _ in merged]


def check(paths: list) -> list:
    failures = []
    for path in paths:
        source = path.read_text(encoding="utf-8-sig")
        items = python_items(source) if path.suffix == ".py" else script_items(source)
        for line, text, lines in items:
            found = problems(text, lines)
            if found:
                failures.append(f"{path.relative_to(ROOT)}:{line} has {', '.join(found)}")
    return failures


def tracked() -> list:
    names = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    suffixes = {".py", ".ts", ".tsx", ".mjs"}
    return [
        ROOT / name
        for name in names
        if Path(name).suffix in suffixes and not name.endswith(".d.ts") and (ROOT / name).is_file()
    ]


if __name__ == "__main__":
    failures = check(tracked())
    print("\n".join(failures) or "Comments and docstrings are one sentence each.")
    sys.exit(1 if failures else 0)
