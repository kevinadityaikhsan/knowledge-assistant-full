import asyncio
import io
from collections.abc import Iterator
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from knowledge_assistant.indexing import ocr
from knowledge_assistant.settings import Settings
from knowledge_assistant.usage.tracker import UsageTracker


@pytest.mark.parametrize("concurrency", [-1, 0])
def test_ocr_requires_positive_concurrency(concurrency: int) -> None:
    with pytest.raises(ValidationError) as rejected:
        Settings(llm_concurrency=concurrency)
    assert rejected.value.errors()[0]["loc"] == ("llm_concurrency",)
    assert Settings(llm_concurrency=1).llm_concurrency == 1


@pytest.mark.parametrize("fail", [False, True])
async def test_ocr_serializes_a_sliding_window_and_preserves_order_and_failure(
    monkeypatch: pytest.MonkeyPatch, fail: bool
) -> None:
    writer = PdfWriter()
    resource = DecodedStreamObject()
    resource.set_data(b"x" * 65536)
    shared = writer._add_object(resource)
    for _ in range(9):
        page = writer.add_blank_page(width=100, height=100)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/XObject"): DictionaryObject({NameObject("/Shared"): shared})}
        )
    buffer = io.BytesIO()
    writer.write(buffer)
    real_writer = ocr.PdfWriter
    serialized = []

    def page_writer() -> PdfWriter:
        serialized.append(True)
        return real_writer()

    monkeypatch.setattr(ocr, "PdfWriter", page_writer)
    monkeypatch.setattr(ocr.settings, "llm_concurrency", 2)
    monkeypatch.setattr(ocr, "_page_message", lambda page, n: n)
    fast, slow, later, started = (asyncio.Event() for _ in range(4))
    active = maximum = 0

    async def invoke(numbers: list[ocr.SystemMessage | int], **kwargs: object) -> SimpleNamespace:
        nonlocal active, maximum
        assert isinstance(numbers[0], ocr.SystemMessage)
        number = numbers[-1]
        assert isinstance(number, int)
        active += 1
        maximum = max(maximum, active)
        if active == 2:
            started.set()
        if number == 3:
            later.set()
        try:
            await (slow if number == 1 else fast).wait()
            if fail and number == 2:
                raise RuntimeError("OCR failed")
            return AIMessage(str(number))
        finally:
            active -= 1

    monkeypatch.setattr(ocr, "chat_model", lambda _: SimpleNamespace(ainvoke=invoke))

    async def progress(count: int) -> None:
        pass

    with closing(ocr.split_pages(buffer.getvalue())) as pages:
        assert isinstance(pages, Iterator) and not serialized
        task = asyncio.create_task(ocr.transcribe(pages, UsageTracker(), progress))
        await asyncio.wait_for(started.wait(), 2)
        assert len(serialized) == 2
        fast.set()
        if fail:
            with pytest.raises(RuntimeError, match="OCR failed"):
                await task
        else:
            await asyncio.wait_for(later.wait(), 2)
            assert not slow.is_set()
            slow.set()
            assert await task == [str(number) for number in range(1, 10)]
    assert maximum == 2 and active == 0


async def test_a_transcription_holds_characters_rather_than_html_entities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def progress(_: int) -> None:
        return None

    page = AIMessage("Terms &amp; pay&nbsp;&lt; 5 days", response_metadata={"status": "completed"})
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=page))
    monkeypatch.setattr(ocr, "chat_model", lambda _: model)
    assert await ocr.transcribe([b"page"], UsageTracker(), progress) == ["Terms & pay\xa0< 5 days"]


@pytest.mark.parametrize(
    "message",
    [
        AIMessage("The first half", response_metadata={"status": "incomplete"}),
        AIMessage([{"type": "refusal", "refusal": "I can't help with that."}]),
    ],
    ids=["cut off", "refused"],
)
async def test_a_page_without_its_whole_transcription_fails(
    monkeypatch: pytest.MonkeyPatch, message: AIMessage
) -> None:
    async def invoke(*_: object, **__: object) -> AIMessage:
        return message

    async def progress(_: int) -> None:
        return None

    monkeypatch.setattr(ocr, "chat_model", lambda _: SimpleNamespace(ainvoke=invoke))
    with pytest.raises(ValueError, match="page 1 is incomplete"):
        await ocr.transcribe([b"page"], UsageTracker(), progress)
