"""Read-only SQL in a locked in-memory DuckDB connection holding only a question's tables."""

import contextlib
import json
import math
import os
import tempfile
import threading
from dataclasses import dataclass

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
                result = self.connection.execute(sql)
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
        return {
            "columns": columns,
            "rows": [[_value(value) for value in row] for row in rows[:MAX_RESULT_ROWS]],
            "truncated": len(rows) > MAX_RESULT_ROWS,
            "tables": sorted(tables & self.aliases),
        }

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
