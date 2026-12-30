"""Deterministic OpenAI and System One responses for local flow checks."""

import json
import re

import httpx

from knowledge_assistant.shared.html import printed

STATEMENT = "Reimbursement claims are submitted within 30 days of the expense date."
OCR = f"<h1>Mock page</h1><p>{STATEMENT}</p>"
RESPONSES: dict[str, str | dict] = {
    "chat": "This is a canned answer about the document's reimbursement deadline [1].",
    "analyze": {
        "in_scope": True,
        "language": "en",
        "intent": "knowledge",
        "topic": "",
        "question": "",
        "reasoning_effort": "low",
        "unsafe": False,
    },
    "ocr": OCR,
    "suggest": {
        "language": "en",
        "questions": [
            {
                "en": "By when must a reimbursement claim be submitted?",
                "id": "Kapan batas waktu pengajuan klaim penggantian biaya?",
                "facts": [1],
                "sql": "",
            }
        ],
    },
    "review": {"language": "English", "changes": []},
    "coverage": {"level": "full", "missing": "", "documents_lack_it": False},
    # A canned answer can't specify a worksheet, so mock indexing keeps its cells as passages.
    "specify": {
        "tables": [],
        "left_out": [{"cell_range": "A1:XFD1048576", "reason": "Mock mode reads no tables."}],
    },
    "summarize": "This synthetic document describes reimbursement claims and their deadline.",
    "title": "Reimbursement claims",
    "memory": {"memory": [{"id": "0", "text": "The user prefers concise answers."}]},
}


def respond(request: httpx.Request) -> httpx.Response:
    payload = json.loads(request.content)
    if request.url.path.endswith("/systemone"):
        return decision_response(payload)
    alias = payload["model"]
    built = {"split": split_response, "extract": extract_response}
    if alias not in RESPONSES and alias not in built:
        return httpx.Response(400, json={"error": {"message": "Unknown mock endpoint."}})
    content = built[alias](payload) if alias in built else RESPONSES[alias]
    schema = payload.get("response_format", {}).get("json_schema", {}).get("schema", {})
    if schema.get("properties", {}).get("question", {}).get("minLength"):
        content = {"question": "When are reimbursement claims due?"}
    if isinstance(content, dict) and "properties" in schema:
        content = {key: value for key, value in content.items() if key in schema["properties"]}
    text = content if isinstance(content, str) else json.dumps(content)
    if request.url.path.endswith("/responses"):
        return httpx.Response(
            200,
            json={
                "id": "resp-mock",
                "object": "response",
                "created_at": 0,
                "model": alias,
                "status": "completed",
                "output": [
                    {
                        "id": "msg-mock",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": text, "annotations": []}],
                    }
                ],
                "usage": {"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
            },
        )
    base = {"id": "chatcmpl-mock", "created": 0, "model": alias}
    usage = {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}
    if payload.get("stream"):
        chunks = [
            {
                **base,
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
            },
            {
                **base,
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            },
            {**base, "object": "chat.completion.chunk", "choices": [], "usage": usage},
        ]
        body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
    return httpx.Response(
        200,
        json={
            **base,
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text, "refusal": None},
                    "finish_reason": "stop",
                }
            ],
            "usage": usage,
        },
    )


def _words(numbered: str) -> list[tuple[int, str]]:
    """Each numbered word of a text a model reads, with its number and its printed characters."""
    parts = re.split(r"⟨(\d+)⟩", printed(numbered))
    return [(int(n), text.split()[0]) for n, text in zip(parts[1::2], parts[2::2], strict=True)]


def _stretch(words: list[tuple[int, str]], wanted: str) -> dict:
    """The stretch of the numbered words that spell the wanted text."""
    count = len(wanted.split())
    for at in range(len(words) - count + 1):
        if " ".join(word for _, word in words[at : at + count]) == wanted:
            (first, first_word), (last, last_word) = words[at], words[at + count - 1]
            return {"first": first, "first_word": first_word, "last": last, "last_word": last_word}
    raise ValueError(f"The mock passage does not print {wanted!r}.")


def split_response(payload: dict) -> dict:
    """Each block of the passage as one statement, from its first word to its last."""
    passage = json.loads(payload["messages"][-1]["content"])
    return {
        "blocks": [
            {
                "id": block["id"],
                "statements": [
                    {"first": 0, "first_word": _words(block["words"])[0][1]}
                    | {"label": 0, "leads": False}
                ],
            }
            for block in passage["blocks"]
        ]
    }


def extract_response(payload: dict) -> dict:
    """The mock page's one fact, pointing to the words of its second statement."""
    words = _words(json.loads(payload["messages"][-1]["content"])["passage"])
    claim = {"id": "e1", "name": "Reimbursement claim", "type": "activity", "kind": None}
    claim |= {"surface": _stretch(words, "Reimbursement claims"), "aliases": []}
    fact = {"subject": "e1", "force": "obligation", "action": "is submitted", "object": None}
    fact |= {"value": [_stretch(words, "within 30 days of the expense date.")], "constraints": []}
    # The mock page's second statement, after its heading, states the fact.
    fact |= {"based_on": None, "statement": STATEMENT, "places": ["s2"]}
    return {"entities": [claim], "facts": [fact]}


def decision_response(payload: dict) -> httpx.Response:
    defaults = {
        "language": "en",
        "intent": "knowledge",
        "reasoning_effort": payload["state"].get("initial_effort", "low"),
    }
    answers = {}
    for name, question in payload["questions"].items():
        if question["type"] == "noul":
            answers[name] = {
                "type": "noul",
                "noul": 0.99
                if name.startswith(("in_scope", "passage_", "table_", "alike_", "open_"))
                else 0.01,
            }
        elif question["type"] == "score":
            count = len(question["criteria"])
            level = ("low", "medium", "high").index(defaults[name]) if name in defaults else 0
            probabilities = {
                str(n): 0.99 if n == level else 0.01 / (count - 1) for n in range(count)
            }
            answers[name] = {
                "type": "score",
                "score": sum(n * chance for n, chance in enumerate(probabilities.values())),
                "probabilities": probabilities,
                "confidence": 0.98,
            }
        else:
            selected = defaults.get(name, next(iter(question["criteria"])))
            count = len(question["criteria"])
            answers[name] = {
                "type": "choice",
                "choice": selected,
                "probabilities": {
                    key: 0.99 if key == selected else 0.01 / (count - 1)
                    for key in question["criteria"]
                },
                "confidence": (0.99 - 1 / count) / (1 - 1 / count),
            }
    return httpx.Response(
        200,
        json={
            "model": "jev-1.16.0",
            "answers": answers,
            "usage": {"input_tokens": 50, "output_tokens": 20},
        },
    )
