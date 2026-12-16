"""Read-only SQL in a locked in-memory DuckDB connection holding only a question's tables."""

import contextlib
import copy
import json
import math
import os
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass

import duckdb

from knowledge_assistant.tables.cited_cells import REFERENCE_ROWS
from knowledge_assistant.tables.observations import PERIOD, wholes

# shortcut: one thread and 256 MB per connection suit the 250,000-cell limit, so raise both with it.
MEMORY_LIMIT = "256MB"
SECONDS = 5
# Rows a result holds, beyond which a chart's dots merge on a phone.
MAX_RESULT_ROWS = 300
# Characters of one text value in a result, beyond which it is cut.
MAX_TEXT = 500
COLUMN = {"class": "COLUMN_REF", "type": "COLUMN_REF", "alias": "", "query_location": 0}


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
    modifiers = {modifier["type"] for modifier in node.get("modifiers", [])}
    if not plain or not modifiers <= {"ORDER_MODIFIER", "LIMIT_MODIFIER"}:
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
    return {"table": table, "columns": columns}


def limited(tree: dict, rows: int) -> bool:
    """Whether the query's LIMIT can have kept rows out of a result of this many."""
    for modifier in tree["statements"][0]["node"].get("modifiers", []):
        if modifier["type"].startswith("LIMIT"):
            most = ((modifier["limit"] or {}).get("literal") or {}).get("text", "")
            counted = modifier["limit_type"] == "ROW_COUNT" and most.isdigit()
            # A result with room left holds every row, unless an OFFSET passed over the first.
            return bool(modifier["offset"]) or not counted or rows >= int(most)
    return False


def sorted_by(tree: dict) -> str:
    """The column a query sorts its rows by first, or an empty name."""
    for modifier in tree["statements"][0]["node"].get("modifiers", []):
        if modifier["type"] == "ORDER_MODIFIER":
            names = modifier["orders"][0]["expression"].get("column_names") or [""]
            return names[-1].lower()
    return ""


def reading(tree: dict, each: bool, columns: list[str]) -> tuple[str, dict] | None:
    """The query's tree changed to list these columns of each row it reads from its one table."""
    statements = tree.get("statements") or []
    node = statements[0]["node"] if len(statements) == 1 else {}
    source = node.get("from_table") or {}
    if node.get("type") != "SELECT_NODE" or source.get("type") != "BASE_TABLE":
        return None
    if node["cte_map"]["map"]:
        return None
    changed = copy.deepcopy(tree)
    select = changed["statements"][0]["node"]
    listed = [{**COLUMN, "column_names": [name]} for name in columns]
    if each:
        # Beside each result row, so its order and limit stay the query's own.
        select["select_list"] = [*select["select_list"], *listed]
    else:
        select.update(
            select_list=listed,
            group_expressions=[],
            group_sets=[],
            having=None,
            qualify=None,
            aggregate_handling="STANDARD_HANDLING",
            modifiers=[],
        )
    return source["table_name"].lower(), changed


# The FROM clause of a SELECT that reads no table.
NOTHING = {"type": "EMPTY", "alias": "", "sample": None, "query_location": 0}
AGGREGATES = {"sum", "avg", "min", "max", "count", "count_star"}
# Aggregates that a row and the rows it holds change twice, as the greatest or least is one of them.
ADDING = {"sum", "avg", "count", "count_star"}
# Operations whose result keeps its operands' unit and decimals: adding, subtracting and picking.
SAME_UNIT = {"+", "-", "sum", "avg", "min", "max", "abs", "coalesce"}


def _nodes(tree: object) -> Iterator[dict]:
    """Every object of a query's tree, the tree itself first."""
    parts = tree if isinstance(tree, list) else []
    if isinstance(tree, dict):
        yield tree
        parts = tree.values()
    for part in parts:
        yield from _nodes(part)


def added_rows(tree: dict) -> list[tuple[str, dict]]:
    """For a query that adds rows up, each table it reads and the tree listing the rows read."""
    if not any(node.get("function_name") in ADDING for node in _nodes(tree)):
        return []
    [statement] = tree["statements"]
    named = statement["node"]["cte_map"]
    found = []
    for node in _nodes(tree):
        if node.get("type") != "SELECT_NODE":
            continue
        alone = {**tree, "statements": [{**statement, "node": {**node, "cte_map": {"map": []}}}]}
        if listed := reading(alone, False, ["row_kind", "row_group"]):
            # A condition of this SELECT can name a part the query defines before it.
            listed[1]["statements"][0]["node"]["cte_map"] = named
            found.append(listed)
    return found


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


def _operands(node: dict, names: dict[str, str]) -> list[tuple[str | None, str]] | None:
    """The stored columns an expression adds, subtracts or picks among, or None for any other."""
    kind = node.get("class")
    if kind == "COLUMN_REF":
        found = _reference(node, names)
        return [found] if found else None
    if kind == "CONSTANT":
        return []
    if kind == "CAST":
        parts = [node["child"]]
    elif kind == "CASE":
        parts = [check["then_expr"] for check in node["case_checks"]] + [node["else_expr"]]
    elif kind == "FUNCTION" and node.get("function_name") in SAME_UNIT:
        parts = [a.get("expression", a) for a in node.get("arguments", node.get("children", []))]
    else:
        return None
    found: list[tuple[str | None, str]] = []
    for part in parts:
        inner = _operands(part, names)
        if inner is None:
            return None
        found += inner
    return found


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
        elif operands := _operands(item, names):
            found.append({"table": None, "column": None, "aggregate": None, "operands": operands})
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
            named = "SELECT table_name FROM duckdb_columns() WHERE column_name = ?"
            # The tables holding a row per period, whose cells lie in a column for each.
            self.periodic = {
                name for (name,) in self.connection.execute(named, [PERIOD]).fetchall()
            }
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
                wholes = self._wholes(parsed)
                blocked = None
                # A hint never fails the query, as one whose condition names its own output would.
                with contextlib.suppress(duckdb.BinderException):
                    blocked = self._blocked(parsed) if read == [] else None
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
            "limited": limited(parsed, len(rows)),
            "sorted_by": sorted_by(parsed),
            "tables": sorted(tables & self.aliases),
            "projection": lineage,
            "origins": origins(parsed),
            # The sheet rows read, one past the reference limit so a longer read shows as too long.
            "read_rows": read,
            "wholes": wholes,
            "blocked": blocked,
        }

    def beside(self, sql: str, columns: list[str]) -> dict | None:
        """A plain projection run again with more of its rows' stored columns, or None."""
        with self.lock:
            if self.closed:
                raise QueryError("The tables are closed.")
            tree = self.connection.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0]
            changed = reading(json.loads(tree), True, columns)
            if changed is None:
                return None
            again = self.connection.execute(
                "SELECT json_deserialize_sql(?)", [json.dumps(changed[1])]
            ).fetchone()[0]
        # DuckDB's binder decides whether every result row is one table row, as an aggregate is not.
        try:
            found = self.run(again)
        except QueryError:
            return None
        return found if found["projection"] else None

    def _listed(self, tree: dict) -> duckdb.DuckDBPyConnection:
        """The rows of a query given as its tree."""
        sql = "SELECT json_deserialize_sql(?)"
        return self.connection.execute(
            self.connection.execute(sql, [json.dumps(tree)]).fetchone()[0]
        )

    def _wholes(self, parsed: dict) -> list[str]:
        """The groups and totals a query adds up together with rows they already hold."""
        found: dict[str, None] = {}
        for table, tree in added_rows(parsed):
            if table in self.aliases:
                # A SELECT inside another can need the rows around it, and then is left unread.
                with contextlib.suppress(duckdb.BinderException):
                    found |= dict.fromkeys(wholes(self._listed(tree).fetchall()))
        return list(found)

    def _read(self, parsed: dict) -> list[tuple] | None:
        """The `_row` and any period of each row the query read from its one table."""
        # DuckDB's binder decides whether every result row is one row of the table.
        for each in (True, False):
            found = reading(parsed, each, ["_row"])
            if found is None or found[0] not in self.aliases:
                return None
            if periodic := found[0] in self.periodic:
                found = reading(parsed, each, ["_row", PERIOD])
            try:
                listed = self._listed(found[1]).fetchmany(REFERENCE_ROWS + 1)
            except duckdb.BinderException:
                continue
            except duckdb.Error:
                # Showing where a result comes from never fails the query that found it.
                return None
            return [row[-2:] if periodic else (row[-1], None) for row in listed]
        return None

    def _blocked(self, parsed: dict) -> list[str] | None:
        """When no row meets a query's conditions, those without any one of which some row does."""
        found = reading(parsed, False, ["_row"])
        if found is None or found[0] not in self.aliases:
            return None
        [statement] = found[1]["statements"]
        where = statement["node"]["where_clause"]

        def reads(condition: dict | None) -> bool:
            node = {**statement["node"], "where_clause": condition}
            tree = {**found[1], "statements": [{**statement, "node": node}]}
            return self._listed(tree).fetchone() is not None

        if not where or reads(where):
            return None
        conditions = where["children"] if where["type"] == "CONJUNCTION_AND" else []
        blocked = []
        for at, condition in enumerate(conditions):
            rest = conditions[:at] + conditions[at + 1 :]
            if reads({**where, "children": rest} if len(rest) > 1 else rest[0]):
                blocked.append(self._written(condition, found[1]))
        return blocked

    def _written(self, condition: dict, tree: dict) -> str:
        """A condition of a query's tree as SQL."""
        [statement] = tree["statements"]
        node = {**statement["node"], "select_list": [condition], "where_clause": None}
        alone = {**tree, "statements": [{**statement, "node": {**node, "from_table": NOTHING}}]}
        sql = self.connection.execute("SELECT json_deserialize_sql(?)", [json.dumps(alone)])
        return sql.fetchone()[0].removeprefix("SELECT ")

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

    def shown_places(self, alias: str, columns: list[str], rows: list[int]) -> set[int]:
        """The decimals the cells of value columns show in these rows."""
        shown = " UNION ".join(
            f'SELECT "{name}_shown" AS text FROM "{alias}" WHERE list_contains(?, _row)'
            for name in columns
        )
        with self.lock:
            if self.closed:
                raise QueryError("The tables are closed.")
            found = self.connection.execute(
                f"SELECT DISTINCT length(regexp_extract(text, '\\.(\\d+)', 1)) FROM ({shown}) "
                "WHERE regexp_matches(text, '\\d')",
                [rows] * len(columns),
            ).fetchall()
        return {places for (places,) in found}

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
