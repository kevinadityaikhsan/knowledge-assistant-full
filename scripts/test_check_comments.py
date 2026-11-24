# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Checks that the comment check flags long comments and leaves machine-read ones alone."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_comments import problems, python_items, script_items


def flagged(items: list) -> list:
    return [line for line, text, lines in items if problems(text, lines)]


def main() -> None:
    python = '''# /// script
# requires-python = ">=3.13"
# ///
"""One sentence for the module."""


def first() -> None:
    """Two sentences here. This is the second."""
    # shortcut: a limit, so a remedy.
    value = 1  # noqa: E501
    # A comment over
    # two lines.
    return None


def second() -> None:
    """A clause; another clause."""
'''
    assert flagged(python_items(python)) == [8, 11, 17]
    script = """/** One sentence. */
// A comment; with a semicolon.
const route = "**/api/v1/items*/";
/**
 * Two lines
 * of block comment.
 */
"""
    assert flagged(script_items(script)) == [2, 4]
    print("Comment check tests passed.")


main()
