"""Page splitting and OCR: each PDF page goes inline to the LLM, which returns Markdown."""

import asyncio
import base64
import io
from collections.abc import Awaitable, Callable

from langchain_core.messages import HumanMessage
from pypdf import PdfReader, PdfWriter

from knowledge_assistant.clients.llm import chat_model, gather_calls
from knowledge_assistant.metrics import OCR_PAGES
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker

OCR_PROMPT = """Transcribe this document page to Markdown.
- Keep the reading order, headings, lists and tables (as Markdown tables).
- Describe charts, photos and diagrams in one short sentence in square brackets.
- Output only the page content, with no comments of your own."""


def split_pages(pdf: bytes) -> list[bytes]:
    pages = []
    for page in PdfReader(io.BytesIO(pdf)).pages:
        writer = PdfWriter()
        writer.add_page(page)
        buffer = io.BytesIO()
        writer.write(buffer)
        pages.append(buffer.getvalue())
    return pages


def _page_message(page: bytes, number: int) -> HumanMessage:
    data = base64.b64encode(page).decode()
    return HumanMessage(
        content=[
            {"type": "text", "text": OCR_PROMPT},
            {
                "type": "file",
                "file": {
                    "filename": f"page-{number}.pdf",
                    "file_data": f"data:application/pdf;base64,{data}",
                },
            },
        ]
    )


async def transcribe(
    pages: list[bytes], tracker: UsageTracker, progress: Callable[[int], Awaitable[None]]
) -> list[str]:
    model = chat_model("ocr")
    semaphore = asyncio.Semaphore(settings.llm_concurrency)

    async def one(number: int, page: bytes) -> str:
        async with semaphore:
            message = await model.ainvoke(
                [_page_message(page, number)], config={"callbacks": [tracker]}
            )
        OCR_PAGES.inc()
        await progress(1)
        return message.text

    return await gather_calls(one(n, page) for n, page in enumerate(pages, start=1))
