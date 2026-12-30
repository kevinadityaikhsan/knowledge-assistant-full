"""Settings for unit tests, which connect to no real service."""

import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

os.environ.update(
    {
        "MONGODB_URI": "mongodb://localhost:1/?serverSelectionTimeoutMS=100",
        "NEO4J_PASSWORD": "test",
        "S3_ACCESS_KEY": "test",
        "S3_SECRET_KEY": "test",
        "LITELLM_API_KEY": "test",
        "LLM_MODE": "mock",
        "JWT_SECRET": "unit-test-secret-0123456789abcdef0123456789",
        "MEM0_TELEMETRY": "false",
        "MEM0_DIR": tempfile.gettempdir() + "/knowledge-memory-tests",
        "LITELLM_CONFIG": str(Path(__file__).resolve().parents[3] / "infra/litellm/config.yaml"),
    }
)


@pytest.fixture(autouse=True)
def no_graph_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """An extraction stays on its chunk in memory, as no graph runs beside unit tests."""

    async def keep(_: list[dict]) -> None:
        return None

    monkeypatch.setattr("knowledge_assistant.indexing.extract.keep_extractions", keep)


class Records:
    """An in-memory collection of lineage records, which a test reads back as `rows`."""

    def __init__(self) -> None:
        self.rows: dict[object, dict] = {}

    @staticmethod
    def _holds(value: object, wanted: object) -> bool:
        if isinstance(wanted, dict) and "$in" in wanted:
            return bool(set(value if isinstance(value, list) else [value]) & set(wanted["$in"]))
        if isinstance(wanted, dict) and "$size" in wanted:
            return (len(value) if isinstance(value, list) else 0) == wanted["$size"]
        if isinstance(wanted, dict) and "$lt" in wanted:
            return isinstance(value, int) and value < wanted["$lt"]
        if isinstance(wanted, dict) and "$ne" in wanted:
            return value != wanted["$ne"]
        if isinstance(wanted, dict) and "$exists" in wanted:
            return (value is not None) == bool(wanted["$exists"])
        return value == wanted or (isinstance(value, list) and wanted in value)

    def _matches(self, row: dict, query: dict) -> bool:
        for key, wanted in query.items():
            if key == "$or":
                if not any(self._matches(row, part) for part in wanted):
                    return False
                continue
            value: object = row
            for part in key.split("."):
                value = value.get(part) if isinstance(value, dict) else None
            if not self._holds(value, wanted):
                return False
        return True

    async def insert_one(self, row: dict) -> None:
        self.rows[row.get("_id", len(self.rows))] = dict(row)

    async def insert_many(self, rows: list[dict]) -> None:
        for row in rows:
            await self.insert_one(row)

    @staticmethod
    def _changed(row: dict, change: dict) -> None:
        row |= change.get("$set", {})
        for key, added in change.get("$addToSet", {}).items():
            held = row.setdefault(key, [])
            for item in added["$each"] if isinstance(added, dict) else [added]:
                if item not in held:
                    held.append(item)
        for key, gone in change.get("$pull", {}).items():
            row[key] = [item for item in row.get(key, []) if item not in gone["$in"]]

    async def update_one(self, query: dict, change: dict) -> None:
        for key in list(self.find(query).rows)[:1]:
            self._changed(self.rows[key], change)

    async def update_many(self, query: dict, change: dict) -> None:
        for key in list(self.find(query).rows):
            self._changed(self.rows[key], change)

    async def find_one(self, query: dict, _: dict | None = None) -> dict | None:
        return next(iter(self.find(query).rows.values()), None)

    def find(self, query: dict, _: dict | None = None) -> "Records":
        picked = Records()
        picked.rows = {k: r for k, r in self.rows.items() if self._matches(r, query)}
        return picked

    def sort(self, key: str, order: int) -> "Records":
        picked = Records()

        def at(row: dict) -> str:
            for part in key.split("."):
                row = row.get(part, {}) if isinstance(row, dict) else {}
            return str(row or "")

        ordered = sorted(self.rows.items(), key=lambda item: at(item[1]))
        picked.rows = dict(ordered[::-1] if order < 0 else ordered)
        return picked

    def __aiter__(self) -> AsyncIterator[dict]:
        return self._each()

    async def _each(self) -> AsyncIterator[dict]:
        for row in list(self.rows.values()):
            yield row

    async def to_list(self) -> list[dict]:
        return sorted(self.rows.values(), key=lambda row: str(row.get("started_at", "")))

    async def distinct(self, key: str, query: dict) -> list:
        found = [row[key] for row in self.find(query).rows.values() if key in row]
        flat = [v for each in found for v in (each if isinstance(each, list) else [each])]
        return list(dict.fromkeys(flat))

    async def delete_many(self, query: dict) -> None:
        for key in list(self.find(query).rows):
            del self.rows[key]


@pytest.fixture(autouse=True)
def lineage_records(monkeypatch: pytest.MonkeyPatch) -> dict[str, Records]:
    """The runs, answers and decisions a test writes, held in memory as no database runs."""
    held = {name: Records() for name in ("activities", "answers", "decisions")}
    for name, records in held.items():
        monkeypatch.setattr(f"knowledge_assistant.lineage.{name}", records)
    monkeypatch.setattr("knowledge_assistant.documents.service.activities", held["activities"])
    monkeypatch.setattr("knowledge_assistant.documents.service.decisions", held["decisions"])
    monkeypatch.setattr("knowledge_assistant.spaces.router.activities", held["activities"])
    monkeypatch.setattr("knowledge_assistant.knowledge.graph_store.activities", held["activities"])
    for name, records in held.items():
        monkeypatch.setattr(f"knowledge_assistant.indexing.lineage_check.{name}", records)
    return held
