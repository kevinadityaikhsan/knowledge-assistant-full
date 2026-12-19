"""The answer to a request for documents: each one found, what it states on the topic and where."""

import json
import re
from itertools import batched
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.config import get_stream_writer
from pydantic import BaseModel, create_model

from knowledge_assistant import tracing
from knowledge_assistant.chat.citations import MARKER
from knowledge_assistant.chat.prompts import FIND_SYSTEM, LANGUAGES, RESPONSE_STYLE
from knowledge_assistant.clients.llm import chat_model, gather_calls
from knowledge_assistant.retrieval.finder import find

# Documents one model call describes, so a long list is written by several calls at once.
DESCRIBED_TOGETHER = 10
TEXTS = {
    "en": {
        "every": "The [Documents](/documents) page lists every document and filters them by space. "
        "Name a topic here to find the documents about it.",
        "none": "No document on this topic was found in the spaces and documents this chat "
        "searches.",
        "found": "Documents found: {count}",
        "related": "Possibly related:",
    },
    "id": {
        "every": "Halaman [Documents](/documents) memuat semua dokumen dan dapat disaring menurut "
        "ruang. Sebutkan sebuah topik di sini untuk mencari dokumen yang membahasnya.",
        "none": "Tidak ada dokumen tentang topik ini yang ditemukan di ruang dan dokumen yang "
        "dicari chat ini.",
        "found": "Dokumen ditemukan: {count}",
        "related": "Mungkin terkait:",
    },
}


def _form(group: tuple[dict, ...]) -> type[BaseModel]:
    """A reply with a field for each document, which can cite that document's sources alone."""
    fields = {}
    for n, document in enumerate(group, 1):
        numbers = tuple(range(1, len(document["sources"]) + 1))
        field = create_model(
            f"Document{n}", source=(Literal[numbers], ...), sentence=(str | None, ...)
        )
        fields[f"document_{n}"] = (field, ...)
    return create_model("Descriptions", **fields)


async def _described(
    group: tuple[dict, ...], request: str, system: str, effort: str
) -> list[tuple[dict, str]]:
    """Each document's source that answers best, with a sentence on it, empty when none does."""
    task = {"request": request}
    for n, document in enumerate(group, 1):
        task[f"document_{n}"] = {
            "name": document["filename"],
            "summary": document["summary"] or "",
            "sources": {
                str(number): source["text"] for number, source in enumerate(document["sources"], 1)
            },
        }
    model = chat_model("chat", reasoning_effort=effort, timeout=180)
    reply = await model.with_structured_output(_form(group), method="json_schema").ainvoke(
        [SystemMessage(system), HumanMessage(json.dumps(task, ensure_ascii=False))]
    )
    found = []
    for n, document in enumerate(group, 1):
        chosen = getattr(reply, f"document_{n}")
        # Only code gives numbers, and an item is one line.
        sentence = " ".join(MARKER.sub("", chosen.sentence or "").split())
        found.append((document["sources"][chosen.source - 1], sentence))
    return found


def _name(source: dict) -> str:
    """A file name as plain Markdown text, since one such as `Plan [2].pdf` holds a marker."""
    return re.sub(r"([\\`*_\[\]])", r"\\\1", source["filename"])


def listed(described: list[tuple[dict, str]], language: str) -> tuple[str, list[dict]]:
    """The answer and its sources: a list of what documents state, then those only related."""
    texts = TEXTS[language]
    stated = [(source, sentence) for source, sentence in described if sentence]
    related = [source for source, sentence in described if not sentence]
    items = [
        f"- **{_name(source)}**: {sentence} [{n}]" for n, (source, sentence) in enumerate(stated, 1)
    ]
    parts = (
        [texts["found"].format(count=len(items)), "\n".join(items)] if items else [texts["none"]]
    )
    if related:
        names = [f"{_name(source)} [{n}]" for n, source in enumerate(related, len(items) + 1)]
        parts.append(f"{texts['related']} {'; '.join(names)}")
    return "\n\n".join(parts), [source for source, _ in stated] + related


async def find_documents(state: dict) -> dict:
    """Answers with every document found on the topic, or points to the page that lists all."""
    write, analysis = get_stream_writer(), state["analysis"]
    if not analysis.topic.strip():
        answer, sources = TEXTS[analysis.language]["every"], []
    else:
        write({"event": "status", "data": {"step": "searching", "space_ids": state["space_ids"]}})
        names = state["space_names"]
        spaces = {space_id: names.get(space_id, "") for space_id in state["space_ids"]}
        found = await find(analysis.topic, analysis.question, spaces, state.get("document_ids"))
        effort = state.get("effort_override") or "low"
        write({"event": "status", "data": {"step": "writing", "effort": effort}})
        language = LANGUAGES[analysis.language]
        system = f"{FIND_SYSTEM.format(language=language)}\n\n{RESPONSE_STYLE}"
        groups = await gather_calls(
            _described(group, analysis.question, system, effort)
            for group in batched(found, DESCRIBED_TOGETHER, strict=False)
        )
        answer, sources = listed([item for group in groups for item in group], analysis.language)
        tracing.record_evidence(state["question"], sources)
    write({"event": "token", "data": {"text": answer}})
    return {"answer": answer, "status": "completed", "sources": sources}
