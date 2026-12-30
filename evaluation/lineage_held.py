"""A scorer's runs, answers and decisions held in memory, as its cases are no data of the app's."""

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager

from knowledge_assistant import lineage


class Held:
    """The records of one lineage collection, kept in memory for the scorer's run."""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    async def insert_one(self, row: dict) -> None:
        self.rows.append(dict(row))

    async def insert_many(self, rows: list[dict]) -> None:
        self.rows += [dict(row) for row in rows]

    async def update_one(self, query: dict, change: dict) -> None:
        for row in self.find(query).rows[:1]:
            row |= change.get("$set", {})
            for key, added in change.get("$addToSet", {}).items():
                held = row.setdefault(key, [])
                for item in added["$each"] if isinstance(added, dict) else [added]:
                    if item not in held:
                        held.append(item)

    def find(self, query: dict) -> "Held":
        picked = Held()
        picked.rows = [row for row in self.rows if all(row.get(k) == v for k, v in query.items())]
        return picked

    def sort(self, key: str, order: int) -> "Held":
        picked = Held()
        picked.rows = sorted(self.rows, key=lambda row: row[key], reverse=order < 0)
        return picked

    async def __aiter__(self) -> AsyncIterator[dict]:
        for row in self.rows:
            yield row


@contextmanager
def scored(name: str) -> Iterator[dict[str, Held]]:
    """Runs a scorer as one activity whose lineage stays in memory, never in the app's store."""
    held = {store: Held() for store in ("activities", "answers", "decisions")}
    saved = {store: getattr(lineage, store) for store in held}
    for store, records in held.items():
        setattr(lineage, store, records)
    try:
        with lineage.acting(f"evaluation-{name}"):
            yield held
    finally:
        for store, records in saved.items():
            setattr(lineage, store, records)
