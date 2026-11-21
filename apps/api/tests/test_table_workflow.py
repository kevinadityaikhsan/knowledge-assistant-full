import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import openpyxl
import pytest
from bson import ObjectId
from openpyxl.worksheet.table import Table

from knowledge_assistant.chat import tables
from knowledge_assistant.documents import spreadsheets


def test_named_tables_keep_separate_ranges_and_headers() -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    for row in [["Region", "Amount"], ["North", 5], ["South", 8]]:
        sheet.append(row)
    sheet.append([])
    for row in [["Code", "Rate"], ["A", 0.2], ["B", 0.4]]:
        sheet.append(row)
    sheet.add_table(Table(displayName="Amounts", ref="A1:B3"))
    sheet.add_table(Table(displayName="Rates", ref="A5:B7"))
    stream = io.BytesIO()
    book.save(stream)
    result = spreadsheets.read(stream.getvalue(), "xlsx")[0]
    assert [(t["name"], t["cell_range"]) for t in result.tables] == [
        ("Amounts", "A1:B3"),
        ("Rates", "A5:B7"),
    ]
    assert result.tables[1]["columns"] == ["Code", "Rate"]


async def test_discovery_without_passage_hits_and_one_plan_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = "a" * 24
    document = {"_id": ObjectId(key), "filename": "Data.csv", "source_format": "csv"}
    find = AsyncMock(return_value=[document])
    monkeypatch.setattr(
        tables, "documents", SimpleNamespace(find=lambda *a, **k: SimpleNamespace(to_list=find))
    )
    monkeypatch.setattr(
        tables.storage, "get_source", AsyncMock(return_value=b"Name,Amount\nA,5\nB,8\n")
    )
    discovery = tables.Discovery(
        inspections=[tables.Inspection(document_id=key, worksheet="Sheet1", cell_range="A1:B3")]
    )
    operation = dict(
        document_id=key,
        worksheet="Sheet1",
        cell_range="A2:B3",
        operation="sum",
        columns=["B"],
        cells=[],
        filters=[],
        precision="raw",
        descending=False,
        limit=10,
    )
    planner = AsyncMock(
        side_effect=[
            discovery,
            tables.Plan(operations=[tables.Operation(**{**operation, "columns": ["Z"]})]),
            tables.Plan(operations=[tables.Operation(**operation)]),
        ]
    )
    monkeypatch.setattr(tables, "_plan", planner)
    result, error = await tables.enrich(
        {"space_ids": ["default"], "analysis": SimpleNamespace(question="Total amount?")}, []
    )
    assert error is None and '"value": "13"' in result[0]["text"]
    assert planner.await_count == 3
    assert "execution_error" in planner.call_args.args[2]
