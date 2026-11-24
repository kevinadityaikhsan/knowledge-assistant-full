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
# A sentence ends at a full stop, question or exclamation mark before a space and another word.
SENTENCE_END = re.compile(r"[.!?](?=\s+[\w(\"`'])")
ABBREVIATIONS = re.compile(r"\b(?:e\.g|i\.e|etc|vs|cf)\.|\.{3}", re.I)
# A heading such as `# --- api ---` names the section below it rather than describing code.
HEADING = re.compile(r"-{3,} .* -{3,}")
CODE_SPAN = re.compile(r"`[^`]*`")
# Comments that are machine-read rather than prose.
DIRECTIVES = (
    "noqa",
    "type:",
    "pragma",
    "pyright:",
    "ruff:",
    "fmt:",
    "!",
    "requires-python",
    "dependencies",
    "eslint-",
    "@ts-",
    "<reference",
    "syntax=",
    "shellcheck",
)
SCRIPTS = {".ts", ".tsx", ".mjs", ".js", ".css"}
HASHES = {".sh", ".yaml", ".yml", ".toml", ".properties", ".example"}


def problems(text: str, lines: int) -> list:
    found = []
    flat = CODE_SPAN.sub("code", ABBREVIATIONS.sub("abbreviation", " ".join(text.split())))
    if SENTENCE_END.search(flat):
        found.append("more than one sentence")
    if ";" in flat:
        found.append("a semicolon")
    if lines > 1:
        found.append("more than one line")
    return found


def _docstrings(tree: ast.Module) -> list:
    """Docstrings of modules, classes and functions, and the strings that follow an assignment."""
    items = []
    for node in ast.walk(tree):
        if isinstance(node, DEFINITIONS) and ast.get_docstring(node, clean=True):
            first = node.body[0]
            lines = first.end_lineno - first.lineno + 1
            items.append((first.lineno, ast.get_docstring(node, clean=True), lines, False))
        body = node.body if isinstance(node, ast.Module | ast.ClassDef) else []
        for before, after in zip(body, body[1:], strict=False):
            text = after.value if isinstance(after, ast.Expr) else None
            assigned = isinstance(before, ast.Assign | ast.AnnAssign)
            if assigned and isinstance(text, ast.Constant) and isinstance(text.value, str):
                lines = after.end_lineno - after.lineno + 1
                items.append((after.lineno, text.value.strip(), lines, False))
    return items


def python_items(source: str) -> list:
    items = _docstrings(ast.parse(source))
    comments = [
        (token.start[0], token.string[1:].strip(), token.line.strip().startswith("#"))
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT
    ]
    texts = [text for _, text, _ in comments]
    # A script block counts only once it is closed, as PEP 723 reads it.
    start = texts.index("/// script") if "/// script" in texts else None
    end = texts.index("///", start) if start is not None and "///" in texts[start:] else None
    for index, (line, text, alone) in enumerate(comments):
        inside = end is not None and start <= index <= end
        if text and not inside and not text.startswith(DIRECTIVES):
            items.append((line, text, 1, alone))
    return _joined(items)


def _regex_allowed(code: str) -> bool:
    """Whether a slash here starts a regular expression rather than a division."""
    last = code.rstrip()[-1:] if code.strip() else ""
    return last == "" or last in "(,=:[!&|?{};+-*%~^" or code.rstrip().endswith("return")


def _skip_regex(source: str, index: int) -> int:
    within = False
    index += 1
    while index < len(source) and source[index] != "\n":
        char = source[index]
        if char == "\\":
            index += 1
        elif char == "[":
            within = True
        elif char == "]":
            within = False
        elif char == "/" and not within:
            return index + 1
        index += 1
    return index


def _skip_string(source: str, index: int) -> int:
    quote, index = source[index], index + 1
    while index < len(source) and source[index] != quote:
        if source[index] == "\\":
            index += 1
        elif quote != "`" and source[index] == "\n":
            break
        index += 1
    return index + 1


def script_items(source: str, line_comments: bool = True) -> list:
    """Block and line comments outside strings, template literals and regular expressions."""
    items, index, code = [], 0, ""
    while index < len(source):
        char, pair = source[index], source[index : index + 2]
        line = source.count("\n", 0, index) + 1
        if pair == "/*":
            end = source.find("*/", index + 2)
            end = len(source) if end < 0 else end
            body = source[index + 2 : end].removeprefix("*")
            text = " ".join(part.strip(" *") for part in body.splitlines()).strip()
            items.append((line, text, body.strip().count("\n") + 1, False))
            index = end + 2
        elif pair == "//" and line_comments:
            end = source.find("\n", index)
            end = len(source) if end < 0 else end
            alone = not source[source.rfind("\n", 0, index) + 1 : index].strip()
            text = source[index + 2 : end].lstrip("/").strip()
            if text and not text.startswith(DIRECTIVES):
                items.append((line, text, 1, alone))
            index = end
        elif char in "'\"`":
            index = _skip_string(source, index)
            code += "x"
        elif char == "/" and _regex_allowed(code):
            index = _skip_regex(source, index)
            code += "x"
        else:
            code = (code + char)[-20:]
            index += 1
    return _joined(items)


def hash_items(source: str, marker: str = "#") -> list:
    """Whole-line comments of shell, YAML, TOML and similar files."""
    items = []
    for number, raw in enumerate(source.splitlines(), 1):
        stripped = raw.strip()
        if stripped.startswith(marker):
            text = stripped[len(marker) :].strip()
            if text and not text.startswith(DIRECTIVES) and not HEADING.fullmatch(text):
                items.append((number, text, 1, True))
    return _joined(items)


def _joined(items: list) -> list:
    """Line comments alone on consecutive lines read as one comment."""
    merged: list = []
    for line, text, lines, joins in sorted(items, key=lambda item: item[0]):
        last = merged[-1] if merged else None
        if last and joins and last[3] and last[0] + last[2] == line:
            merged[-1] = (last[0], last[1] + " " + text, last[2] + 1, True)
        else:
            merged.append((line, text, lines, joins))
    return [(line, text, lines) for line, text, lines, _ in merged]


def items_of(path: Path, source: str) -> list:
    if path.suffix == ".py":
        return python_items(source)
    if path.suffix in SCRIPTS:
        return script_items(source, line_comments=path.suffix != ".css")
    if path.suffix == ".sql":
        return hash_items(source, "--")
    return hash_items(source)


def check(paths: list) -> list:
    failures = []
    for path in paths:
        for line, text, lines in items_of(path, path.read_text(encoding="utf-8-sig")):
            found = problems(text, lines)
            if found:
                failures.append(f"{path.relative_to(ROOT)}:{line} has {', '.join(found)}")
    return failures


def checked(name: str) -> bool:
    path = Path(name)
    known = path.suffix in {".py", ".sql", *SCRIPTS, *HASHES} or path.name.startswith("Dockerfile")
    return known and not name.endswith(".d.ts") and (ROOT / name).is_file()


def tracked() -> list:
    names = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    return [ROOT / name for name in names if checked(name)]


if __name__ == "__main__":
    failures = check(tracked())
    print("\n".join(failures) or "Comments and docstrings are one sentence each.")
    sys.exit(1 if failures else 0)
