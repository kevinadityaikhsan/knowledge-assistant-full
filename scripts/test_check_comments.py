# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Checks that the comment check flags long comments and leaves machine-read ones alone."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_comments import hash_items, problems, python_items, script_items


def flagged(items: list) -> list:
    return [line for line, text, lines in items if problems(text, lines)]


def main() -> None:
    python = '''#!/usr/bin/env python
# /// script
# requires-python = ">=3.13"
# ///
"""One sentence for the module."""

LIMIT = 5
"""An attribute docstring. With a second sentence."""


def first() -> None:
    """Two sentences here. This is the second."""
    # shortcut: a limit, so a remedy.
    value = 1  # noqa: E501
    # A comment over
    # two lines.
    a = 1  # One trailing comment.
    b = 2  # Another trailing comment.
    # Uses a store, e.g. Redis, with `a; b` as its key.
    c = 3
    # First. 2nd sentence.
    return None  # pyright: ignore[reportReturnType]


def second() -> None:
    """A clause; another clause."""
'''
    found = flagged(python_items(python))
    assert found == [8, 12, 15, 21, 26], found
    unclosed = '# /// script\n# requires-python = ">=3.13"\n\n# One. Two.\nx = 1\n'
    found = flagged(python_items(unclosed))
    assert found == [4], found
    script = """/** One sentence. */
// A comment; with a semicolon.
const route = "**/api/v1/items*/";
const css = `
  /* color: red; */
`;
const pattern = /\\/\\/ not a comment/;
/**
 * Two lines
 * of block comment.
 */
const x = 1; // Two. Sentences.
const view = <div>{/* A clause; and another. */}</div>;
/// Prose after three slashes. And more.
/// <reference types="node" />
// eslint-disable-next-line no-console
// @ts-expect-error: the value is checked at runtime; see below.
"""
    found = flagged(script_items(script))
    assert found == [2, 8, 12, 13, 14], found
    shell = "#!/bin/sh\n# --- api ---\n# One sentence.\nset -eu\n# One; two.\nKEY=1 # not read\n"
    found = flagged(hash_items(shell))
    assert found == [5], found
    print("Comment check tests passed.")


main()
