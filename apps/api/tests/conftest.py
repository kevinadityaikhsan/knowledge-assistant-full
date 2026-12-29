"""Settings for unit tests, which connect to no real service."""

import os
import tempfile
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

    async def keep(_: dict) -> None:
        return None

    monkeypatch.setattr("knowledge_assistant.indexing.extract.keep_extraction", keep)
