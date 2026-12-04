"""Settings for unit tests, which connect to no real service."""

import os
import tempfile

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
    }
)


@pytest.fixture(autouse=True)
def no_retry_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed Jev call asks again at once, twice."""
    monkeypatch.setattr("knowledge_assistant.decisions.RETRY_SECONDS", (0, 0))
