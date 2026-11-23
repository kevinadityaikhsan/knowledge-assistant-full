"""LiteLLM wire format, retry boundaries, and deterministic local responses."""

import json

import httpx
import openai
import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from knowledge_assistant.chat.graph import Analysis
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.mock_llm import respond
from knowledge_assistant.indexing.ocr import OCR_PROMPT, _page_message
from knowledge_assistant.usage.tracker import UsageTracker


def test_adapter_preserves_the_alias_and_effort_override() -> None:
    alias = "chat"
    model = llm.chat_model(alias)
    assert model.model_name == alias
    assert model.openai_api_base == "http://litellm:4000/v1"
    assert model.openai_api_key.get_secret_value() == "test"
    assert model.reasoning_effort is None and model.request_timeout == 120
    assert model.max_retries == 0
    overridden = llm.chat_model(alias, reasoning_effort="high", timeout=12)
    assert overridden.reasoning_effort == "high" and overridden.request_timeout == 12


async def test_schema_and_inline_pdf_survive_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = []

    def capture(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        endpoint = "responses" if requests[-1]["model"] == "ocr" else "chat/completions"
        assert str(request.url) == f"http://litellm:4000/v1/{endpoint}"
        assert request.headers["authorization"] == "Bearer test"
        return respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        model = llm.chat_model("analyze").with_structured_output(Analysis, method="json_schema")
        result = await model.ainvoke([HumanMessage(content="When do I submit a claim?")])
        assert result.language == "en" and result.in_scope
        tracker = UsageTracker()
        page = await llm.chat_model("ocr").ainvoke(
            [SystemMessage(content=OCR_PROMPT), _page_message(b"%PDF-1.7 test", 1)],
            config={"callbacks": [tracker]},
        )
        assert page.text.startswith("# Mock page")
        assert tracker.input_tokens == 50 and tracker.output_tokens == 20 and tracker.cost > 0
    assert requests[0]["response_format"]["type"] == "json_schema"
    assert requests[1]["store"] is False
    assert requests[1]["input"][0]["role"] == "system"
    assert requests[1]["input"][0]["content"] == OCR_PROMPT
    assert requests[1]["input"][1]["content"][0] == {
        "type": "input_file",
        "filename": "page-1.pdf",
        "file_data": "data:application/pdf;base64,JVBERi0xLjcgdGVzdA==",
        "detail": "high",
    }


async def test_stream_reports_usage_to_application_accounting() -> None:
    tracker = UsageTracker()
    chunks = [
        chunk
        async for chunk in llm.chat_model("chat", streaming=True).astream(
            "When do I submit a claim?", config={"callbacks": [tracker]}
        )
    ]
    assert "[1]" in "".join(chunk.text for chunk in chunks)
    assert tracker.input_tokens == 50 and tracker.output_tokens == 20
    assert tracker.cost > 0


async def test_litellm_retries_so_the_client_sends_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def reject(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        body = {"error": {"message": "Rate limit reached", "type": "rate_limit"}}
        return httpx.Response(429, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        with pytest.raises(openai.RateLimitError):
            await llm.chat_model("chat").ainvoke("Question")
    assert len(calls) == 1
