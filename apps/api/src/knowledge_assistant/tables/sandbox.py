"""Read-only SQL over a question's tables: a DuckDB connection that holds only those tables.

The tables are attached before the connection is locked; after that it reads no file, reaches
no network, can't change its own settings and runs one SELECT at a time within memory, time
and row limits. The SQL comes from the model, so the limits guard against its mistakes.
"""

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


class QueryError(ValueError):
    """A query the sandbox refused or that failed; its message goes back to the model."""


@dataclass
class Source:
    """One table a question may query: the database file holding it and its name there."""

    data: bytes
    table: str


class Workspace:
    """The tables of one question, each queried by the alias it is given (`a1`, `a2`, ...)."""

    def __init__(self, sources: dict[str, Source]) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.connection = duckdb.connect(config={"threads": 1, "memory_limit": MEMORY_LIMIT})
        files: dict[int, str] = {}
        for alias, source in sources.items():
            key = id(source.data)
            if key not in files:
                files[key] = f"f{len(files)}"
                path = os.path.join(self.folder.name, f"{files[key]}.duckdb")
                with open(path, "wb") as file:
                    file.write(source.data)
                self.connection.execute(f"ATTACH '{path}' AS {files[key]} (READ_ONLY)")
            self.connection.execute(
                f'CREATE VIEW "{alias}" AS SELECT * FROM {files[key]}."{source.table}"'
            )
        self.connection.execute("SET enable_external_access = false")
        self.connection.execute("SET lock_configuration = true")

    def run(self, sql: str) -> dict:
        """The query's columns and up to MAX_RESULT_ROWS rows, with the full row count."""
        try:
            statements = self.connection.extract_statements(sql)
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
            "rows": [list(row) for row in rows[:MAX_RESULT_ROWS]],
            "truncated": len(rows) > MAX_RESULT_ROWS,
        }

    def close(self) -> None:
        self.connection.close()
        self.folder.cleanup()
