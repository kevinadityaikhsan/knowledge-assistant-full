"""Deterministic OpenAI and System One responses for local flow checks."""

import json

import httpx

STATEMENT = "Reimbursement claims are submitted within 30 days of the expense date."
OCR = f"# Mock page\n\n{STATEMENT}"
STATEMENTS = {
    "entities": [
        {
            "name": "Reimbursement claim",
            "type": "process",
            "names": ["Reimbursement claims"],
            "holds": None,
        }
    ],
    "statements": [
        {
            "passage": 0,
            "quote": STATEMENT,
            "record": {
                "kind": "rule",
                "actors": [],
                "action": "submit",
                "object": "Reimbursement claim",
                "condition": None,
                "exception": None,
                "deadline": "within 30 days of the expense date",
                "limit": None,
                "applies_to": None,
            },
            "text": STATEMENT,
        }
    ],
}
RESPONSES: dict[str, str | dict] = {
    "chat": "This is a canned answer about the document's reimbursement deadline [1].",
    "analyze": {
        "in_scope": True,
        "language": "en",
        "intent": "knowledge",
        "catalog_topic": "",
        "question": "",
        "entity_keywords": ["reimbursement"],
        "theme_keywords": ["expense policy"],
        "reasoning_effort": "low",
        "unsafe": False,
    },
    "ocr": OCR,
    "outline": {"headings": [{"first": 0, "last": 0, "level": 1}], "contents": []},
    "extract": {
        "entities": [
            {
                "name": "Reimbursement claim",
                "surface": "Reimbursement claims",
                "type": "process",
                "description": "Claims for business expenses.",
                "aliases": [],
            }
        ],
        "facts": [
            {
                "subject": "Reimbursement claim",
                "predicate": "has_deadline",
                "object": None,
                "value": "within 30 days of the expense date",
                "condition": None,
                "statement": STATEMENT,
                "quote": STATEMENT,
            }
        ],
    },
    "suggest": {
        "language": "en",
        "questions": [
            {
                "en": "By when must a reimbursement claim be submitted?",
                "id": "Kapan batas waktu pengajuan klaim penggantian biaya?",
                "facts": [1],
            }
        ],
    },
    "review": {"changes": [], "verdicts": []},
    "coverage": {"level": "full", "missing": ""},
    "summarize": "This synthetic document describes reimbursement claims and their deadline.",
    "describe": {
        "kind": "policy",
        "pronouns": [],
        "actors": [{"name": "Employee", "type": "role", "names": ["employees"]}],
        "reader": "",
        "applies_to": "Employees who claim reimbursement",
        "jurisdiction": "",
        "edition": "",
        "summary": "This synthetic document describes reimbursement claims and their deadline.",
    },
    "title": "Reimbursement claims",
    "memory": {"memory": [{"id": "0", "text": "The user prefers concise answers."}]},
}


def respond(request: httpx.Request) -> httpx.Response:
    payload = json.loads(request.content)
    if request.url.path.endswith("/systemone"):
        return decision_response(payload)
    alias = payload["model"]
    if alias not in RESPONSES:
        return httpx.Response(400, json={"error": {"message": "Unknown mock endpoint."}})
    content = RESPONSES[alias]
    schema = payload.get("response_format", {}).get("json_schema", {}).get("schema", {})
    if alias == "analyze" and "group_rows" in schema.get("properties", {}):
        # A table structure the mock can't confirm leaves the names derived from the headers.
        content = {
            "title": "",
            "description": "",
            "columns": [],
            "header_rows": [],
            "group_rows": [],
            "total_rows": [],
            "subtotal_rows": [],
        }
    if alias == "extract" and "statements" in schema.get("properties", {}):
        content = STATEMENTS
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
                # A statement's passage states it, so checked statements stay in mock mode.
                "noul": 0.99
                if name in {"in_scope", "query_aligned", "evidence_sufficient"}
                or name.endswith("_said")
                else 0.01,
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
            "model": "jev-1.14.0",
            "answers": answers,
            "usage": {"input_tokens": 50, "output_tokens": 20},
        },
    )
