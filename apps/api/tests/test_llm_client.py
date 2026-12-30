"""LiteLLM wire format, retry boundaries, and deterministic local responses."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from knowledge_assistant.chat.coverage import Coverage
from knowledge_assistant.chat.graph import Analysis
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.mock_llm import STATEMENT, respond
from knowledge_assistant.indexing.changes import Changes
from knowledge_assistant.indexing.extract import Extraction
from knowledge_assistant.indexing.ocr import OCR_PROMPT, _picture_part
from knowledge_assistant.indexing.statements import Split
from knowledge_assistant.indexing.suggest import Suggestions
from knowledge_assistant.tables.structure import SheetSpec
from knowledge_assistant.usage.tracker import UsageTracker


def test_adapter_preserves_the_alias_and_effort_override() -> None:
    alias = "chat"
    model = llm.chat_model(alias)
    assert model.model_name == alias
    assert model.openai_api_base == "http://litellm:4000/v1"
    assert model.openai_api_key.get_secret_value() == "test"
    assert model.reasoning_effort is None and model.request_timeout == 180
    assert model.max_retries == 0
    overridden = llm.chat_model(alias, reasoning_effort="high", deadline=12)
    assert overridden.reasoning_effort == "high" and overridden.request_timeout == 12


async def test_schema_and_inline_picture_survive_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
            [
                SystemMessage(content=OCR_PROMPT),
                HumanMessage(content=[_picture_part(b"PNG")]),
            ],
            config={"callbacks": [tracker]},
        )
        assert page.text.startswith("<h1>Mock page</h1>")
        assert tracker.input_tokens == 50 and tracker.output_tokens == 20 and tracker.cost > 0
    assert requests[0]["response_format"]["type"] == "json_schema"
    assert requests[1]["input"][0]["role"] == "system"
    assert requests[1]["input"][0]["content"] == OCR_PROMPT
    assert requests[1]["input"][1]["content"][0] == {
        "type": "input_image",
        "image_url": "data:image/png;base64,UE5H",
        "detail": "high",
    }


async def test_every_live_call_waits_its_turn_sized_by_its_text_and_pictures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []
    monkeypatch.setattr(llm.model_queue, "wait", AsyncMock(side_effect=calls.append))
    hooks = {"request": [llm._turn]}
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), event_hooks=hooks) as c:
        monkeypatch.setattr(llm, "http_client", lambda _: c)
        await llm.chat_model("analyze").ainvoke([HumanMessage(content="When is it due?")])
        picture = _picture_part(b"P" * 300_000)
        await llm.chat_model("ocr").ainvoke([HumanMessage(content=[picture])])
    asked, page = calls
    assert (asked.account, asked.background) == ("openai", False)
    assert (page.requests_per_second, page.tokens_per_second) == (5_000 / 60, 2_000_000 / 60)
    # A picture counts as its allowance, not as the 400,000 characters of its base64 text.
    assert page.background and llm.PICTURE_TOKENS <= page.tokens < llm.PICTURE_TOKENS + 1_000
    jev = llm._call(httpx.Request("POST", "http://x", json={"model": "decide_indexing"}))
    assert (jev.account, jev.requests_per_second, jev.background) == ("typesafe", 80, True)


async def test_both_live_clients_send_each_call_at_its_turn() -> None:
    async with llm.http_client.__wrapped__("live") as client:
        assert client.event_hooks["request"] == [llm._turn]
    with llm._sync_http_client.__wrapped__("live") as client:
        assert client.event_hooks["request"] == [llm._turn_blocking]


@pytest.mark.parametrize(
    ("alias", "schema"),
    [
        ("analyze", Analysis),
        ("coverage", Coverage),
        ("extract", Extraction),
        ("review", Changes),
        ("specify", SheetSpec),
        ("split", Split),
        ("suggest", Suggestions),
    ],
)
async def test_each_canned_reply_holds_what_its_alias_is_asked_for(
    alias: str, schema: type[BaseModel]
) -> None:
    model = llm.chat_model(alias).with_structured_output(schema, method="json_schema")
    # Extraction points to the words of the passage it is asked about, as numbered for it.
    words = " ".join(f"⟨{n}⟩{word}" for n, word in enumerate(STATEMENT.split()))
    request = json.dumps({"passage": words}) if alias == "extract" else '{"blocks": []}'
    assert isinstance(await model.ainvoke(request), schema)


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


_REQUEST = httpx.Request("POST", "http://litellm:4000/v1/responses")


def _flaky(*outcomes: object) -> tuple[list, object]:
    """An attempt that raises or returns each outcome in turn, recording what it was handed."""
    handed: list = []
    left = iter(outcomes)

    async def attempt(refused: llm.Refused | None) -> object:
        handed.append(refused)
        outcome = next(left)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return handed, attempt


@pytest.mark.parametrize("environment", ["development", "production"])
async def test_every_environment_asks_again_with_the_refusal_until_an_answer_passes(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    monkeypatch.setattr(llm.settings, "app_env", environment)
    refusals: list[str] = []
    first = llm.Refused("Passage 1: miscopied.", "['Fire exits']")
    handed, attempt = _flaky(first, "statements")
    assert await llm.ask_checked("split", attempt, refusals) == "statements"
    # The retry is handed the refusal, so a call that can correct its answer is told what failed.
    assert handed == [None, first] and refusals == ["Passage 1: miscopied."]
    refused = [llm.Refused(f"Try {n}.") for n in range(4)]
    handed, attempt = _flaky(*refused)
    with pytest.raises(llm.Refused, match="Try 3"):
        await llm.ask_checked("split", attempt)
    assert len(handed) == 1 + llm.REASKS == 4


async def test_development_raises_a_provider_fault_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm.settings, "app_env", "development")
    handed, attempt = _flaky(httpx.ReadTimeout("late"), "never reached")
    with pytest.raises(httpx.ReadTimeout):
        await llm.ask_checked("ocr", attempt)
    assert len(handed) == 1


async def test_a_refusal_and_a_passing_fault_share_one_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm.settings, "app_env", "production")
    late, refused = httpx.ReadTimeout("late"), llm.Refused("Try.")
    handed, attempt = _flaky(late, refused, late, refused, "never reached")
    with pytest.raises(llm.Refused):
        await llm.ask_checked("ocr", attempt)
    # A passing fault keeps the refusal it followed, so the next try still corrects it.
    assert handed == [None, None, refused, refused]


def test_a_correction_of_parts_asks_only_for_the_parts_its_faults_name() -> None:
    answer = SimpleNamespace(model_dump_json=lambda: '{"facts": []}')
    refused = llm.Refused("Passage 1: 1 parts failed.", "Fact 2: word 9 is 'a', not 'b'.")
    assert llm.corrected([], refused) == [] and llm.corrected([answer], None) == []
    (_, whole), (_, asked) = llm.corrected([answer], refused, parts=True)
    assert whole == '{"facts": []}' and "1 parts failed. Fact 2: word 9" in asked
    assert "Give only the parts these faults name" in asked
    assert "Give the whole answer again" in llm.corrected([answer], refused)[1][1]


@pytest.mark.parametrize(
    ("error", "again"),
    [
        (
            openai.RateLimitError(
                "slow", response=httpx.Response(429, request=_REQUEST), body=None
            ),
            True,
        ),
        (httpx.ReadTimeout("late"), True),
        (
            openai.InternalServerError(
                "down", response=httpx.Response(500, request=_REQUEST), body=None
            ),
            True,
        ),
        (
            openai.RateLimitError(
                "exceeded your current quota",
                response=httpx.Response(429, request=_REQUEST),
                body={"type": "insufficient_quota"},
            ),
            False,
        ),
        (ValueError("a defect"), False),
    ],
)
async def test_production_asks_again_after_a_passing_provider_fault_only(
    monkeypatch: pytest.MonkeyPatch, error: Exception, again: bool
) -> None:
    monkeypatch.setattr(llm.settings, "app_env", "production")
    handed, attempt = _flaky(error, "answer")
    if again:
        assert await llm.ask_checked("ocr", attempt) == "answer"
    else:
        with pytest.raises(type(error)):
            await llm.ask_checked("ocr", attempt)
    assert len(handed) == (2 if again else 1)
