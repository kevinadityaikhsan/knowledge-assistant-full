"""Read-only SQL over a question's tables: a DuckDB connection that holds only those tables.

The offered tables are copied into the connection's memory and their files removed before it is
locked; after that it holds no other table and no file path, reads no file, reaches no network,
can't change its own settings and runs one SELECT at a time within memory, time, row and size
limits. The SQL comes from the model, so the limits guard against its mistakes.
"""

import math
import os
import tempfile
import threading
from dataclasses import dataclass

import duckdb

# shortcut: one thread and 256 MB per question's connection; raise both if tables grow beyond
# what the 250,000-cell workbook limit allows.
MEMORY_LIMIT = "256MB"
SECONDS = 5
MAX_RESULT_ROWS = 100
# Characters of one text value in a result; longer text is cut, so a result stays small.
MAX_TEXT = 500


class QueryError(ValueError):
    """A query the sandbox refused or that failed; its message goes back to the model."""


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
                        self.connection.execute(f"ATTACH '{path}' AS {files[key]} (READ_ONLY)")
                    self.connection.execute(
                        f'CREATE TABLE "{alias}" AS SELECT * FROM {files[key]}."{source.table}"'
                    )
                for name in files.values():
                    self.connection.execute(f"DETACH {name}")
            self.connection.execute("SET enable_external_access = false")
            self.connection.execute("SET lock_configuration = true")
        except BaseException:
            self.connection.close()
            raise

    def run(self, sql: str) -> dict:
        """The query's columns, up to MAX_RESULT_ROWS rows, whether more rows were left out, and
        the aliases of the tables it read, as DuckDB's parser names them."""
        try:
            statements = self.connection.extract_statements(sql)
            tables = {name.lower() for name in self.connection.get_table_names(sql)}
        except duckdb.Error as error:
            raise QueryError(f"The SQL could not be parsed: {error}") from None
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise QueryError("Send exactly one SELECT statement.")
        timer = threading.Timer(SECONDS, self.connection.interrupt)
        timer.start()
        try:
            result = self.connection.execute(sql)
            columns = [item[0] for item in result.description]
            rows = result.fetchmany(MAX_RESULT_ROWS + 1)
        except duckdb.InterruptException:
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

    def close(self) -> None:
        """Stops a query still running, then closes the connection."""
        self.connection.interrupt()
        self.connection.close()
