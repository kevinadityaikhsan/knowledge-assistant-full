"""Readiness verifies the LiteLLM aliases without invoking a model."""

import httpx
import pytest

from knowledge_assistant import health
from knowledge_assistant.clients.decisions import TASKS as DECISION_TASKS
from knowledge_assistant.clients.llm import ALIASES


@pytest.mark.parametrize("complete", [False, True])
async def test_litellm_readiness_requires_every_alias(
    monkeypatch: pytest.MonkeyPatch, complete: bool
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://litellm:4000/v1/models"
        assert request.headers["authorization"] == "Bearer test"
        names = [*ALIASES, *DECISION_TASKS] if complete else ["chat"]
        return httpx.Response(200, json={"data": [{"id": name} for name in names]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_: client)
    if complete:
        await health._litellm_ready()
    else:
        with pytest.raises(RuntimeError, match="aliases are missing"):
            await health._litellm_ready()
