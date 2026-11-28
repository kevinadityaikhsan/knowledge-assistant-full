"""Read-only SQL in a locked in-memory DuckDB connection holding only a question's tables."""

import contextlib
import copy
import json
import math
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from decimal import Decimal

import duckdb

# shortcut: one thread and 256 MB per connection suit the 250,000-cell limit, so raise both with it.
MEMORY_LIMIT = "256MB"
SECONDS = 5
MAX_RESULT_ROWS = 100
# Characters of one text value in a result, beyond which it is cut.
MAX_TEXT = 500


class QueryError(ValueError):
    """A refused or failed query, whose message goes back to the model."""


@dataclass
class Source:
    """One table a question may query: the database file holding it and its name there."""

    data: bytes
    table: str


def _col_ref(item: dict, names: set[str]) -> str | None:
    parts = [part.lower() for part in item.get("column_names", [])]
    direct = item.get("class") == "COLUMN_REF" and (len(parts) == 1 or parts[0] in names)
    return parts[-1] if direct and len(parts) <= 2 else None


def projection(tree: dict) -> dict | None:
    """The one table and stored column behind each output of a plain SELECT, or None otherwise."""
    statements = tree.get("statements") or []
    node = statements[0]["node"] if len(statements) == 1 else {}
    source = node.get("from_table") or {}
    plain = (
        node.get("type") == "SELECT_NODE"
        and source.get("type") == "BASE_TABLE"
        and not node["cte_map"]["map"]
        and not node.get("group_expressions")
        and not node.get("group_sets")
        and node.get("aggregate_handling") == "STANDARD_HANDLING"
        and not node.get("having")
        and not node.get("qualify")
        and not node.get("sample")
        and not source.get("sample")
    )
    limit = None
    for modifier in node.get("modifiers", []) if plain else []:
        if modifier["type"] == "LIMIT_MODIFIER":
            literal = (modifier.get("limit") or {}).get("literal") or {}
            counted = modifier.get("limit_type") == "ROW_COUNT" and not modifier.get("offset")
            if not counted or literal.get("kind") not in {"INTEGER", "NULL_LITERAL"}:
                return None
            # LIMIT ALL and LIMIT NULL keep every row.
            limit = int(literal["text"]) if literal["kind"] == "INTEGER" else None
            if limit is not None and limit < 0:
                return None
        elif modifier["type"] != "ORDER_MODIFIER":
            return None
    if not plain:
        return None
    table = source["table_name"].lower()
    names = {table, (source.get("alias") or table).lower()}
    columns, outputs = [], []
    for item in node["select_list"]:
        col = _col_ref(item, names)
        columns.append(col)
        parts = [part.lower() for part in item.get("column_names", [])]
        outputs.append((item.get("alias") or (parts[-1] if parts else "")).lower())
    # Two outputs under one name leave no way to tell which one a figure means.
    if len(set(outputs)) != len(outputs):
        return None
    return {"table": table, "columns": columns, "limit": limit}


ADD_SUB_FUNCS = frozenset({"+", "-"})
SCALE_FUNCS = frozenset({"*", "/", "%", "//"})
ROUND_NULLIF_FUNCS = frozenset({"round", "nullif"})
AGG_VALUE_FUNCS = frozenset({"sum", "avg", "min", "max", "abs", "floor", "ceil", "ceiling"})
WINDOW_VALUE_FUNCS = frozenset({"sum", "avg", "min", "max"})
COUNT_FUNCS = frozenset({"count", "count_star"})


def _cte_names(node: dict) -> set[str]:
    return {
        (e.get("key") or "").lower()
        for e in ((node.get("cte_map") or {}).get("map") or [])
        if isinstance(e, dict)
    }


def _collect_from(node: object, offered: set[str], cte_names: set[str]) -> tuple[set[str], bool]:
    if not isinstance(node, dict):
        return set(), False
    ntype = node.get("type")
    if ntype == "BASE_TABLE":
        tname = (node.get("table_name") or "").lower()
        alias = (node.get("alias") or tname).lower()
        if tname in offered and tname not in cte_names:
            return {alias}, False
        return set(), True
    if ntype == "JOIN":
        la, ln = _collect_from(node.get("left"), offered, cte_names)
        ra, rn = _collect_from(node.get("right"), offered, cte_names)
        return la | ra, ln or rn
    return set(), True


def _num_const_val(node: object) -> float | None:
    if not isinstance(node, dict):
        return None
    cls = node.get("class")
    if cls == "CONSTANT":
        lit = node.get("literal") or {}
        if (lit.get("kind") or "").upper() in {"INTEGER", "NUMERIC", "FLOAT", "DOUBLE", "DECIMAL"}:
            try:
                return float(lit.get("text"))
            except (TypeError, ValueError):
                return None
    if cls == "CAST":
        return _num_const_val(node.get("child"))
    if cls == "FUNCTION" and (node.get("function_name") or "").lower() in ADD_SUB_FUNCS:
        args = _fn_children(node)
        if len(args) == 1 and (inner := _num_const_val(args[0])) is not None:
            return -inner if node.get("function_name") == "-" else inner
    return None


def _is_nonzero_const(node: object) -> bool:
    val = _num_const_val(node)
    return val is not None and val != 0.0


def _fn_children(node: dict) -> list[dict]:
    raw_args = node.get("arguments") or node.get("children") or []
    return [
        a["expression"] if isinstance(a, dict) and "expression" in a else a
        for a in raw_args
        if isinstance(a, dict)
    ]


def _grounded_fn(
    fn: str,
    args: list[dict],
    base_aliases: set[str],
    has_non_base: bool,
    offered: set[str],
    ctes: set[str],
) -> bool:
    if fn in COUNT_FUNCS:
        return (not args and not has_non_base) or (
            bool(args) and _grounded_value(args[0], base_aliases, has_non_base, offered, ctes)
        )
    if not args:
        return False
    if fn in ADD_SUB_FUNCS or fn in AGG_VALUE_FUNCS:
        return all(_grounded_value(a, base_aliases, has_non_base, offered, ctes) for a in args)
    if fn in SCALE_FUNCS:
        grounded = [_grounded_value(a, base_aliases, has_non_base, offered, ctes) for a in args]
        return any(grounded) and all(
            ok or _is_nonzero_const(a) for ok, a in zip(grounded, args, strict=True)
        )
    if fn in ROUND_NULLIF_FUNCS:
        return _grounded_value(args[0], base_aliases, has_non_base, offered, ctes) and all(
            _grounded_value(a, base_aliases, has_non_base, offered, ctes)
            or _num_const_val(a) is not None
            for a in args[1:]
        )
    if fn in {"coalesce", "ifnull", "if"}:
        vals = args[1:] if fn == "if" else args
        return bool(vals) and all(
            _grounded_value(a, base_aliases, has_non_base, offered, ctes) for a in vals
        )
    return False


def _grounded_subquery(node: dict, offered: set[str], ctes: set[str]) -> bool:
    if node.get("subquery_type") != "SCALAR":
        return False
    sub = (node.get("subquery") or {}).get("node") or {}
    items = sub.get("select_list") or []
    if sub.get("type") != "SELECT_NODE" or len(items) != 1:
        return False
    sub_ctes = ctes | _cte_names(sub)
    sub_aliases, sub_non_base = _collect_from(sub.get("from_table"), offered, sub_ctes)
    return _grounded_value(items[0], sub_aliases, sub_non_base, offered, sub_ctes)


def _grounded_value(
    node: object,
    base_aliases: set[str],
    has_non_base: bool,
    offered: set[str],
    ctes: set[str],
) -> bool:
    if not isinstance(node, dict) or not base_aliases:
        return False
    cls = node.get("class")
    if cls == "COLUMN_REF":
        parts = [p.lower() for p in node.get("column_names", [])]
        return (
            (parts[0] in base_aliases)
            if len(parts) == 2
            else (len(parts) == 1 and not has_non_base)
        )
    if cls == "CAST":
        return _grounded_value(node.get("child"), base_aliases, has_non_base, offered, ctes)
    if cls == "FUNCTION":
        return _grounded_fn(
            (node.get("function_name") or "").lower(),
            _fn_children(node),
            base_aliases,
            has_non_base,
            offered,
            ctes,
        )
    if cls == "WINDOW":
        fn = (node.get("function_name") or "").lower()
        args = _fn_children(node)
        if fn in COUNT_FUNCS:
            return (not args and not has_non_base) or (
                bool(args) and _grounded_value(args[0], base_aliases, has_non_base, offered, ctes)
            )
        return (
            fn in WINDOW_VALUE_FUNCS
            and bool(args)
            and all(_grounded_value(a, base_aliases, has_non_base, offered, ctes) for a in args)
        )
    if cls == "SUBQUERY":
        return _grounded_subquery(node, offered, ctes)
    if cls == "CASE":
        checks = node.get("case_checks") or []
        else_expr = node.get("else_expr")
        thens = [c.get("then_expr") for c in checks if isinstance(c, dict)]
        branches = [*thens, *([else_expr] if else_expr is not None else [])]
        return bool(branches) and all(
            _grounded_value(b, base_aliases, has_non_base, offered, ctes) for b in branches
        )
    return False


def _select_nodes(node: dict) -> list[dict]:
    ntype = node.get("type")
    if ntype == "SELECT_NODE":
        return [node]
    if ntype == "SET_OPERATION_NODE":
        out = []
        for child in node.get("children") or [node.get("left"), node.get("right")]:
            if isinstance(child, dict):
                out.extend(_select_nodes(child))
        return out
    return []


def _classify_item(
    item: dict,
    base_aliases: set[str],
    has_non_base: bool,
    offered: set[str],
    ctes: set[str],
) -> dict:
    sourced = _grounded_value(item, base_aliases, has_non_base, offered, ctes)
    if item.get("class") == "COLUMN_REF":
        parts = [part.lower() for part in item.get("column_names", [])]
        return {"kind": "column", "column": parts[-1] if parts else None, "sourced": sourced}
    if item.get("class") == "FUNCTION":
        fn = (item.get("function_name") or "").lower()
        children = _fn_children(item)
        if fn in COUNT_FUNCS:
            return {"kind": "count", "column": None, "sourced": sourced}
        if fn in {"sum", "avg", "min", "max", "round"} and children:
            child = children[0]
            parts = [p.lower() for p in child.get("column_names", [])]
            col = parts[-1] if child.get("class") == "COLUMN_REF" and parts else None
            return {"kind": "agg", "fn": fn, "column": col, "sourced": sourced}
    return {"kind": "other", "column": None, "sourced": sourced}


def expressions(tree: dict, offered: set[str] | None = None) -> list[dict]:
    """Each SELECT output's expression kind and strict base-table provenance."""
    statements = tree.get("statements") or []
    root = statements[0]["node"] if len(statements) == 1 else {}
    branches = _select_nodes(root)
    if not branches:
        return []
    top_ctes = _cte_names(root)
    valid_tables = {a.lower() for a in (offered or set())}
    first: list[dict] = []
    for idx_b, br in enumerate(branches):
        ctes = top_ctes | _cte_names(br)
        base_aliases, has_non_base = _collect_from(br.get("from_table"), valid_tables, ctes)
        items = br.get("select_list", [])
        if idx_b == 0:
            first = [
                _classify_item(item, base_aliases, has_non_base, valid_tables, ctes)
                for item in items
            ]
        else:
            for idx, entry in enumerate(first):
                if idx >= len(items) or not _grounded_value(
                    items[idx], base_aliases, has_non_base, valid_tables, ctes
                ):
                    entry["sourced"] = False
    return first


def _value(value: object) -> object:
    """A result value as JSON can carry it: finite numbers, no Decimals, and bounded text."""
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + "…"
    return value


class Workspace:
    """The tables of one question, each queried by the alias it is given (`a1`, `p1`, ...)."""

    def __init__(self, sources: dict[str, Source]) -> None:
        self.aliases = set(sources)
        self.closed = False
        # A query holds the lock while it runs, so closing waits for it to stop.
        self.lock = threading.Lock()
        self.connection = duckdb.connect(config={"threads": 1, "memory_limit": MEMORY_LIMIT})
        try:
            with tempfile.TemporaryDirectory() as folder:
                files: dict[int, str] = {}
                for alias, source in sources.items():
                    key = id(source.data)
                    if key not in files:
                        files[key] = f"f{len(files)}"
                        path = os.path.join(folder, f"{files[key]}.duckdb")
                        with open(path, "wb") as file:
                            file.write(source.data)
                        quoted = path.replace("'", "''")
                        self.connection.execute(f"ATTACH '{quoted}' AS {files[key]} (READ_ONLY)")
                    self.connection.execute(
                        f'CREATE TABLE "{alias}" AS SELECT * FROM {files[key]}."{source.table}"'
                    )
                for name in files.values():
                    self.connection.execute(f"DETACH {name}")
            self.connection.execute("SET enable_external_access = false")
            # EXPLAIN then also returns the bound plan before optimization, which tables() reads.
            self.connection.execute("SET explain_output = 'all'")
            self.connection.execute("SET lock_configuration = true")
        except BaseException:
            self.connection.close()
            raise

    def tables(self, sql: str) -> set[str]:
        """The tables a SELECT reads, as DuckDB binds it, before the optimizer drops any scan."""
        plans = dict(self.connection.execute(f"EXPLAIN (FORMAT JSON) {sql}").fetchall())
        names, stack = set(), json.loads(plans["logical_plan"])
        while stack:
            node = stack.pop()
            info = node.get("extra_info")
            if isinstance(info, dict) and info.get("Table"):
                names.add(info["Table"].rsplit(".", 1)[-1].lower())
            stack.extend(node.get("children", []))
        return names

    def run(self, sql: str, *, include_row: bool = False) -> dict:
        """The query's columns, rows, truncation, projection and expression lineage."""
        with self.lock:
            try:
                statements = self.connection.extract_statements(sql)
            except duckdb.Error as error:
                raise QueryError(f"The SQL could not be parsed: {error}") from None
            if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
                raise QueryError("Send exactly one SELECT statement.")
            if self.closed:
                raise QueryError("The tables are closed.")
            timer = threading.Timer(SECONDS, self._interrupt)
            timer.start()
            try:
                tables = self.tables(sql)
                tree_row = self.connection.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()
                tree = json.loads(tree_row[0])
                lineage = projection(tree)
                exprs = expressions(tree, self.aliases)
                run_sql = sql
                injected = False
                if (
                    include_row
                    and lineage
                    and lineage["table"] in self.aliases
                    and "_row" not in lineage["columns"]
                    and not re.match(r"^\s*SELECT\s+DISTINCT\b", sql, re.I)
                ):
                    appended = copy.deepcopy(tree)
                    appended["statements"][0]["node"]["select_list"].append(
                        {
                            "class": "COLUMN_REF",
                            "type": "COLUMN_REF",
                            "alias": "",
                            "column_names": ["_row"],
                        }
                    )
                    run_sql = self.connection.execute(
                        "SELECT json_deserialize_sql(?)", [json.dumps(appended)]
                    ).fetchone()[0]
                    injected = True
                result = self.connection.execute(run_sql)
                columns = [item[0] for item in result.description]
                rows = result.fetchmany(MAX_RESULT_ROWS + 1)
            except duckdb.InterruptException:
                if self.closed:
                    raise QueryError("The tables are closed.") from None
                raise QueryError(f"The query ran longer than {SECONDS} seconds.") from None
            except duckdb.Error as error:
                raise QueryError(str(error).splitlines()[0][:500]) from None
            finally:
                timer.cancel()
        if injected and lineage is not None:
            lineage = {**lineage, "columns": [*lineage["columns"], "_row"]}
            exprs = [*exprs, {"kind": "column", "column": "_row", "sourced": True}]
        if lineage and (
            lineage["table"] not in self.aliases or len(lineage["columns"]) != len(columns)
        ):
            lineage = None
        return {
            "columns": columns,
            "rows": [[_value(value) for value in row] for row in rows[:MAX_RESULT_ROWS]],
            "truncated": len(rows) > MAX_RESULT_ROWS,
            "tables": sorted(tables & self.aliases),
            "projection": lineage,
            "expressions": exprs if len(exprs) == len(columns) else [],
        }

    def row_kinds(self, alias: str, rows: list[int]) -> dict[str, dict]:
        """Each stored row's kind, visibility and unit, whether or not a query returned them."""
        if alias not in self.aliases:
            raise QueryError(f"No table has the alias {alias}.")
        with self.lock:
            if self.closed:
                raise QueryError("The tables are closed.")
            present = {
                row[1]
                for row in self.connection.execute(f'PRAGMA table_info("{alias}")').fetchall()
            }
            if "row_unit" in present:
                found = self.connection.execute(
                    f'SELECT _row, row_kind, row_hidden, row_unit FROM "{alias}" '
                    "WHERE list_contains(?, _row)",
                    [rows],
                ).fetchall()
                return {
                    str(row): {"kind": kind, "hidden": bool(hidden), "unit": unit}
                    for row, kind, hidden, unit in found
                }
            found = self.connection.execute(
                f'SELECT _row, row_kind, row_hidden FROM "{alias}" WHERE list_contains(?, _row)',
                [rows],
            ).fetchall()
        return {
            str(row): {"kind": kind, "hidden": bool(hidden), "unit": None}
            for row, kind, hidden in found
        }

    def row_shown(
        self, alias: str, rows: list[int], columns: list[str]
    ) -> tuple[list[str], dict[int, list]]:
        """Each stored row's displayed text for companion columns missing from a projection."""
        if alias not in self.aliases or not columns or not rows:
            return [], {}
        with self.lock:
            if self.closed:
                raise QueryError("The tables are closed.")
            present = {
                row[1]
                for row in self.connection.execute(f'PRAGMA table_info("{alias}")').fetchall()
            }
            valid = [col for col in columns if col in present]
            if not valid:
                return [], {}
            quoted = ", ".join(f'"{col}"' for col in valid)
            found = self.connection.execute(
                f'SELECT _row, {quoted} FROM "{alias}" WHERE list_contains(?, _row)',
                [rows],
            ).fetchall()
        return valid, {int(row[0]): [_value(val) for val in row[1:]] for row in found}

    def row_label_values(
        self, alias: str, rows: list[int], columns: list[str]
    ) -> dict[str, list[str]]:
        """Distinct non-null text values for each requested label column over the given rows."""
        if alias not in self.aliases or not columns or not rows:
            return {}
        with self.lock:
            if self.closed:
                raise QueryError("The tables are closed.")
            present = {
                row[1]
                for row in self.connection.execute(f'PRAGMA table_info("{alias}")').fetchall()
            }
            valid = [col for col in columns if col in present]
            if not valid:
                return {}
            quoted = ", ".join(f'"{col}"' for col in valid)
            found = self.connection.execute(
                f'SELECT {quoted} FROM "{alias}" WHERE list_contains(?, _row)',
                [rows],
            ).fetchall()
        out: dict[str, list[str]] = {col: [] for col in valid}
        for rec in found:
            for col, val in zip(valid, rec, strict=True):
                text = "" if val is None else str(val).strip()
                if text and text not in out[col]:
                    out[col].append(text)
        return out

    def _interrupt(self) -> None:
        # A timer firing as the query ends can find the connection already closed.
        with contextlib.suppress(duckdb.ConnectionException):
            self.connection.interrupt()

    def close(self) -> None:
        """Stops a query still running and closes the connection once it has ended."""
        self.closed = True
        # An interrupt that lands before a query starts is lost, so it repeats until the lock frees.
        while not self.lock.acquire(timeout=0.05):
            self._interrupt()
        try:
            self.connection.close()
        finally:
            self.lock.release()
