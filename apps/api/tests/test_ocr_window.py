import asyncio
import io
import json
from collections.abc import Iterator
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from knowledge_assistant.aliases import ALIASES
from knowledge_assistant.clients.llm import REASKS
from knowledge_assistant.indexing import ocr
from knowledge_assistant.indexing.page_file import PageFile
from knowledge_assistant.lineage import acting
from knowledge_assistant.settings import Settings
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.usage.tracker import UsageTracker


@pytest.fixture(autouse=True)
def run() -> Iterator[None]:
    """Each test reads its pages in one indexing run, as the OCR stage does."""
    with acting("run"):
        yield


def printing(monkeypatch: pytest.MonkeyPatch, text: str, *, hidden: bool = False) -> None:
    """Every page's file prints the text, and nothing else is known of it."""
    words = " ".join(text.split())
    held = PageFile(words, "" if hidden else words, [], hidden=hidden, blank=not (text or hidden))
    monkeypatch.setattr(ocr.page_file, "read", lambda _: held)
    monkeypatch.setattr(ocr.page_file, "picture", lambda _, dots: b"PNG")


def numbered(monkeypatch: pytest.MonkeyPatch) -> None:
    """The model is given each page as a picture that its number stands for."""

    async def given(reader: ocr._Reader, _: PageFile) -> list[dict]:
        return [{"type": "input_image", "image_url": str(reader.number)}]

    monkeypatch.setattr(ocr._Reader, "_given", given)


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
    printing(monkeypatch, "1 2 3 4 5 6 7 8 9")
    numbered(monkeypatch)
    fast, slow, later, started = (asyncio.Event() for _ in range(4))
    active = maximum = 0

    async def invoke(messages: list, *_: object) -> AIMessage:
        nonlocal active, maximum
        assert isinstance(messages[0], ocr.SystemMessage)
        number = int(messages[-1].content[0]["image_url"])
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

    with closing(await ocr.split_pages(buffer.getvalue())) as pages:
        assert isinstance(pages, Iterator) and not serialized
        task = asyncio.create_task(ocr.transcribe(pages, UsageTracker(), progress))
        await asyncio.wait_for(started.wait(), 2)
        assert len(serialized) == 2
        fast.set()
        if fail:
            slow.set()
            with pytest.raises(RuntimeError, match="OCR failed"):
                await asyncio.wait_for(task, 2)
        else:
            await asyncio.wait_for(later.wait(), 2)
            assert not slow.is_set()
            slow.set()
            read = [page.record for page in await task]
            assert read == [f"<p>{number}</p>" for number in range(1, 10)]
    # A page that fails starts no further reading, while the one still running finishes.
    assert len(serialized) == (2 if fail else 9) and maximum == 2 and active == 0


async def test_every_page_is_split_from_the_document_as_it_is_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    shown = io.BytesIO()
    writer.write(shown)
    monkeypatch.setattr(ocr.page_file, "as_shown", {b"uploaded": shown.getvalue()}.get)
    assert len([*await ocr.split_pages(b"uploaded")]) == 1


async def test_a_pdf_that_no_reader_can_open_fails_at_once_and_says_what_to_do() -> None:
    with pytest.raises(ApiError, match="damaged and can't be read. Save it again") as failed:
        await ocr.split_pages(b"%PDF-1.7 torn")
    # A client error fails the same way on every attempt, so it isn't tried again.
    assert failed.value.status < 500


async def test_a_retry_transcribes_only_the_pages_that_no_attempt_has_read(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    asked: list[int] = []
    replies: dict[int, str | Exception] = {1: "A &amp; B", 2: "", 3: RuntimeError("late")}

    async def invoke(messages: list, *_: object) -> AIMessage:
        asked.append(int(messages[-1].content[0]["image_url"]))
        if isinstance(reply := replies[asked[-1]], Exception):
            raise reply
        return AIMessage(reply)

    printing(monkeypatch, "A & B, Two, Three")
    numbered(monkeypatch)
    monkeypatch.setattr(ocr.settings, "llm_concurrency", 1)
    monkeypatch.setattr(ocr, "chat_model", lambda _: SimpleNamespace(ainvoke=invoke))
    done = AsyncMock()

    async def attempt() -> list[str]:
        read = await ocr.transcribe([b"1", b"2", b"3"], UsageTracker(), done)
        return [page.record for page in read]

    with pytest.raises(RuntimeError, match="late"):
        await attempt()
    # A page is kept as the model wrote it, so a retry reads it with the conversion of its own day.
    kept = [row["answer"] for row in lineage_records["answers"].rows.values()]
    assert asked == [1, 2, 3] and kept == ["A &amp; B", ""]
    replies |= {2: "Two", 3: "Three"}
    done.reset_mock()
    assert await attempt() == ["<p>A &amp; B</p>", "", "<p>Three</p>"]
    assert asked[3:] == [3] and done.await_count == 3
    moved = ALIASES["ocr"]._replace(model="openai/another-model")
    monkeypatch.setitem(ALIASES, "ocr", moved)
    await attempt()
    assert asked[4:] == [1, 2, 3]


BROKEN = "<table><tr><td>A <table><tr><td>5 mg</td></tr></table></td></tr></table>"
WHOLE = "<table><tr><td>5 mg</td></tr></table>"
# The record states the row group that the HTML standard reads a table's rows in.
RECORDED = "<table><tbody><tr><td>5 mg</td></tr></tbody></table>"


async def test_an_unsound_reading_fails_its_page_once_asked_again_and_is_never_kept(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=AIMessage(BROKEN)))
    monkeypatch.setattr(ocr, "chat_model", lambda _: model)
    printing(monkeypatch, "A 5 mg")
    with pytest.raises(ocr.Refused, match="^Page 1: "):
        await _read()
    # The page is asked again up to its bound, and no unsound reading is kept for a retry to find.
    assert model.ainvoke.await_count == 1 + REASKS
    assert not lineage_records["answers"].rows


def _asked(text: str) -> list[dict]:
    """What a page's first reading sends the model, under the pictures the tests draw."""
    return [ocr._picture_part(b"PNG"), ocr._text_part(text)]


async def test_a_sound_reading_is_kept_with_what_was_asked_and_named_by_its_page(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=AIMessage(WHOLE)))
    monkeypatch.setattr(ocr, "chat_model", lambda _: model)
    printing(monkeypatch, "5 mg")
    (page,) = await ocr.transcribe([b"page"], UsageTracker(), AsyncMock())
    [kept] = lineage_records["answers"].rows.values()
    asked = _asked("5 mg")
    assert page.record == RECORDED and page.answers == [kept["_id"]]
    assert kept["request"] == ocr.request_key("ocr", ocr.OCR_PROMPT, "page", json.dumps(asked))
    assert kept["tries"] == [WHOLE] and kept["activities"] == ["run"]
    assert kept["asked"] == ocr._sent("page", asked) and kept["asked"]["text"].endswith("5 mg")


async def test_a_kept_answer_this_entrance_finds_unsound_is_asked_for_again(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    key = ocr.request_key("ocr", ocr.OCR_PROMPT, "page", json.dumps(_asked("5 mg")))
    old = {"_id": "old", "request": key, "answer": BROKEN, "at": "2026-01-01", "activities": ["a"]}
    lineage_records["answers"].rows["old"] = old
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=AIMessage(WHOLE)))
    monkeypatch.setattr(ocr, "chat_model", lambda _: model)
    printing(monkeypatch, "5 mg")
    assert await _read() == RECORDED and model.ainvoke.await_count == 1
    # The refused answer stays for what was made from it, beside the new one.
    assert old["activities"] == ["a"] and len(lineage_records["answers"].rows) == 2


async def test_a_transcription_holds_characters_rather_than_html_entities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def progress(_: int) -> None:
        return None

    page = AIMessage("Terms &amp; pay&nbsp;&lt; 5 days", response_metadata={"status": "completed"})
    printing(monkeypatch, "Terms & pay < 5 days")
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=page))
    monkeypatch.setattr(ocr, "chat_model", lambda _: model)
    (read,) = await ocr.transcribe([b"page"], UsageTracker(), progress)
    assert read.record == "<p>Terms &amp; pay\xa0&lt; 5 days</p>"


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
    printing(monkeypatch, "The first half")
    with pytest.raises(ApiError, match="^The model didn't finish reading page 1.$") as failed:
        await ocr.transcribe([b"page"], UsageTracker(), progress)
    # A server error is tried again, as another answer can be whole.
    assert failed.value.status >= 500


def _reading(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    """The model gives these answers, and the list names what each was read from."""
    seen: list[str] = []
    left = iter(answers)

    async def invoke(messages: list, *_: object) -> AIMessage:
        seen.append("+".join(part["type"] for part in messages[-1].content))
        return AIMessage(next(left))

    monkeypatch.setattr(ocr, "chat_model", lambda _: SimpleNamespace(ainvoke=invoke))
    return seen


async def _read() -> str:
    return (await ocr.transcribe([b"page"], UsageTracker(), AsyncMock()))[0].record


@pytest.mark.parametrize(
    ("answer", "kept"),
    [("Take 5 mg", "<p>Take 5 mg</p>"), ("\xa0", "")],
    ids=["with text", "without text"],
)
async def test_a_page_that_its_file_confirms_is_read_once(
    monkeypatch: pytest.MonkeyPatch, answer: str, kept: str
) -> None:
    seen = _reading(monkeypatch, answer)
    printing(monkeypatch, "Take 5 mg")
    assert await _read() == kept and seen == ["input_image+text"]


@pytest.mark.parametrize("prints", ["stamp", "Take mg"], ids=["a scan", "a pictured figure"])
@pytest.mark.parametrize(
    ("answers", "kept"),
    [
        (["Take 5 mg", "Take 50 mg"], '<p data-unconfirmed="">Take 5 mg</p>'),
        (["Take 5 mg", "Take 5 mg daily"], '<p data-unconfirmed="">Take 5 mg</p>'),
        (["Take 5 mg", "Take 5 mg"], "<p>Take 5 mg</p>"),
    ],
    ids=["another figure", "a word left out", "two alike"],
)
async def test_what_the_file_misses_is_read_again_from_the_page_drawn_at_another_size(
    monkeypatch: pytest.MonkeyPatch, prints: str, answers: list[str], kept: str
) -> None:
    seen = _reading(monkeypatch, *answers)
    printing(monkeypatch, prints, hidden=False)
    drawn: list[int] = []
    monkeypatch.setattr(ocr.page_file, "picture", lambda _, dots: drawn.append(dots) or b"PNG")
    assert await _read() == kept and seen == ["input_image+text", "input_image+text"]
    assert drawn == [300, 200]


async def test_a_page_with_hidden_text_goes_to_the_model_as_a_picture_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _reading(monkeypatch, "Take 5 mg", "Take 5 mg")
    printing(monkeypatch, "", hidden=True)
    await _read()
    assert seen == ["input_image", "input_image"]


async def test_a_blank_page_asks_the_model_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _reading(monkeypatch)
    printing(monkeypatch, "")
    assert await _read() == "" and not seen
