"""Read-only SQL in a locked in-memory DuckDB connection holding only a question's tables."""

import contextlib
import copy
import json
import math
import os
import tempfile
import threading
from dataclasses import dataclass

import duckdb

from knowledge_assistant.tables.cited_cells import REFERENCE_ROWS

# shortcut: one thread and 256 MB per connection suit the 250,000-cell limit, so raise both with it.
MEMORY_LIMIT = "256MB"
SECONDS = 5
MAX_RESULT_ROWS = 100
# Characters of one text value in a result, beyond which it is cut.
MAX_TEXT = 500
ROW = {"class": "COLUMN_REF", "type": "COLUMN_REF", "alias": "", "query_location": 0}


class QueryError(ValueError):
    """A refused or failed query, whose message goes back to the model."""


@dataclass
class Source:
    """One table a question may query: the database file holding it and its name there."""

    data: bytes
    table: str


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
        parts = [part.lower() for part in item.get("column_names", [])]
        direct = item["class"] == "COLUMN_REF" and (len(parts) == 1 or parts[0] in names)
        columns.append(parts[-1] if direct and len(parts) <= 2 else None)
        outputs.append((item.get("alias") or (parts[-1] if parts else "")).lower())
    # Two outputs under one name leave no way to tell which one a figure means.
    if len(set(outputs)) != len(outputs):
        return None
    return {"table": table, "columns": columns, "limit": limit}


def limited(tree: dict) -> bool:
    """Whether the query keeps only its first rows."""
    modifiers = tree["statements"][0]["node"].get("modifiers", [])
    return any(modifier["type"].startswith("LIMIT") for modifier in modifiers)


def reading(tree: dict, each: bool) -> tuple[str, dict] | None:
    """The query's tree changed to list each row it reads from its one table, by `_row`."""
    statements = tree.get("statements") or []
    node = statements[0]["node"] if len(statements) == 1 else {}
    source = node.get("from_table") or {}
    if node.get("type") != "SELECT_NODE" or source.get("type") != "BASE_TABLE":
        return None
    if node["cte_map"]["map"]:
        return None
    changed = copy.deepcopy(tree)
    select = changed["statements"][0]["node"]
    row = {**ROW, "column_names": ["_row"]}
    if each:
        # Beside each result row, so its order and limit stay the query's own.
        select["select_list"] = [*select["select_list"], row]
    else:
        select.update(
            select_list=[row],
            group_expressions=[],
            group_sets=[],
            having=None,
            qualify=None,
            aggregate_handling="STANDARD_HANDLING",
            modifiers=[],
        )
    return source["table_name"].lower(), changed


AGGREGATES = {"sum", "avg", "min", "max", "count", "count_star"}


def _tables(source: dict) -> dict[str, str]:
    """Each name a FROM clause gives its base tables, the alias and the table's own name."""
    if source.get("type") == "BASE_TABLE":
        table = source["table_name"].lower()
        return {table: table, (source.get("alias") or table).lower(): table}
    if source.get("type") == "JOIN":
        return {**_tables(source.get("left") or {}), **_tables(source.get("right") or {})}
    return {}


def _reference(item: dict, names: dict[str, str]) -> tuple[str | None, str] | None:
    parts = [part.lower() for part in item.get("column_names", [])]
    if item.get("class") != "COLUMN_REF" or not parts or len(parts) > 2:
        return None
    if len(parts) == 2:
        return (names[parts[0]], parts[1]) if parts[0] in names else None
    tables = set(names.values())
    return (tables.pop() if len(tables) == 1 else None, parts[0])


def origins(tree: dict) -> list[dict | None]:
    """Each output's stored table and column, and the one aggregate over it, where it has one."""
    statements = tree.get("statements") or []
    node = statements[0]["node"] if len(statements) == 1 else {}
    # A union's outputs take the columns of its first branch.
    while node.get("type") == "SET_OPERATION_NODE":
        node = node.get("left") or (node.get("children") or [{}])[0]
    if node.get("type") != "SELECT_NODE":
        return []
    names = _tables(node.get("from_table") or {})
    found: list[dict | None] = []
    for item in node["select_list"]:
        if direct := _reference(item, names):
            found.append({"table": direct[0], "column": direct[1], "aggregate": None})
            continue
        name = item.get("function_name")
        arguments = [
            a.get("expression", a) for a in item.get("arguments", item.get("children", []))
        ]
        inner = _reference(arguments[0], names) if len(arguments) == 1 else None
        if item.get("class") == "FUNCTION" and name == "count_star":
            found.append({"table": None, "column": None, "aggregate": "count"})
        elif item.get("class") == "FUNCTION" and name in AGGREGATES and inner:
            found.append({"table": inner[0], "column": inner[1], "aggregate": name})
        else:
            found.append(None)
    return found


def _value(value: object) -> object:
    """A result value as JSON can carry it: no NaN or infinity, and bounded text."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + "…"
    return value


class Workspace:
    """The tables of one question, each queried by the alias it is given (`a1`, `a2`, ...)."""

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

    def run(self, sql: str) -> dict:
        """The query's columns, rows, truncation and the aliases DuckDB's parser finds in it."""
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
                tree = self.connection.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()
                result = self.connection.execute(sql)
                columns = [item[0] for item in result.description]
                rows = result.fetchmany(MAX_RESULT_ROWS + 1)
                parsed = json.loads(tree[0])
                lineage = projection(parsed)
                read = self._read(parsed)
            except duckdb.InterruptException:
                if self.closed:
                    raise QueryError("The tables are closed.") from None
                raise QueryError(f"The query ran longer than {SECONDS} seconds.") from None
            except duckdb.Error as error:
                raise QueryError(str(error).splitlines()[0][:500]) from None
            finally:
                timer.cancel()
        if lineage and (
            lineage["table"] not in self.aliases or len(lineage["columns"]) != len(columns)
        ):
            lineage = None
        return {
            "columns": columns,
            "rows": [[_value(value) for value in row] for row in rows[:MAX_RESULT_ROWS]],
            "truncated": len(rows) > MAX_RESULT_ROWS,
            "limited": limited(parsed),
            "tables": sorted(tables & self.aliases),
            "projection": lineage,
            "origins": origins(parsed),
            # The sheet rows read, one past the reference limit so a longer read shows as too long.
            "read_rows": read,
        }

    def _read(self, parsed: dict) -> list[int] | None:
        """The `_row` of each row the query read from its one table."""
        # DuckDB's binder decides whether every result row is one row of the table.
        for each in (True, False):
            found = reading(parsed, each)
            if found is None or found[0] not in self.aliases:
                return None
            try:
                sql = self.connection.execute(
                    "SELECT json_deserialize_sql(?)", [json.dumps(found[1])]
                ).fetchone()[0]
                listed = self.connection.execute(sql).fetchmany(REFERENCE_ROWS + 1)
            except duckdb.BinderException:
                continue
            except duckdb.Error:
                # Showing where a result comes from never fails the query that found it.
                return None
            numbers = [row[-1] for row in listed]
            return numbers if all(isinstance(n, int) for n in numbers) else None
        return None

    def row_kinds(self, alias: str, rows: list[int]) -> dict[str, dict]:
        """Each stored row's kind and unit, whether or not a query returned them."""
        if alias not in self.aliases:
            raise QueryError(f"No table has the alias {alias}.")
        with self.lock:
            if self.closed:
                raise QueryError("The tables are closed.")
            found = self.connection.execute(
                f'SELECT _row, row_kind, row_unit FROM "{alias}" WHERE list_contains(?, _row)',
                [rows],
            ).fetchall()
        return {str(row): {"kind": kind, "unit": unit} for row, kind, unit in found}

    def labels(self, alias: str, column: str) -> list[str]:
        """Every distinct text of a table's label column."""
        with self.lock:
            if self.closed:
                raise QueryError("The tables are closed.")
            name = column.replace('"', '""')
            found = self.connection.execute(
                f'SELECT DISTINCT trim("{name}") FROM "{alias}" WHERE "{name}" IS NOT NULL'
            ).fetchall()
        return [text for (text,) in found]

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
