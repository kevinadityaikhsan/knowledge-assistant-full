"""Prometheus metrics for chat, LLM calls, indexing and protection, with low-cardinality labels."""

from prometheus_client import Counter, Gauge, Histogram

from knowledge_assistant.aliases import CALLED

CHAT_ANSWERS = Counter("knowledge_chat_answers_total", "Chat answers by outcome", ["status"])
# `effort` is the answer's reasoning effort, with "none" for refusals and canned replies.
CHAT_FIRST_TOKEN = Histogram(
    "knowledge_chat_first_token_seconds",
    "Time from question to the first answer token",
    ["effort"],
    buckets=(0.5, 1, 2, 3, 5, 8, 13, 20, 30, 45, 60),
)
CHAT_ANSWER = Histogram(
    "knowledge_chat_answer_seconds",
    "Time from question to the complete answer",
    ["effort"],
    buckets=(1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120),
)
CHAT_STREAMS = Gauge("knowledge_chat_streams_active", "Answers currently streaming")
CHAT_FEEDBACK = Counter("knowledge_chat_feedback_total", "Answer feedback", ["rating"])

LLM_CALL = Histogram(
    "knowledge_llm_call_seconds",
    "LLM call latency",
    ["purpose"],
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120),
)
LLM_TOKENS = Counter("knowledge_llm_tokens_total", "LLM tokens", ["purpose", "direction"])
LLM_COST = Counter("knowledge_llm_cost_usd_total", "LLM cost in USD", ["purpose"])
LLM_ERRORS = Counter("knowledge_llm_errors_total", "Failed LLM calls", ["purpose", "kind"])

DOCUMENTS_QUEUED = Gauge("knowledge_documents_queued", "Documents waiting for indexing")
# Set by the worker on every poll and indexing step, so it stops when indexing stalls.
INDEXING_PROGRESS = Gauge(
    "knowledge_indexing_progress_timestamp_seconds", "When the worker last made progress"
)
# Housekeeping after a document is published or removed, which stays pending after a failure.
MAINTENANCE_FAILURES = Counter(
    "knowledge_maintenance_failures_total", "Maintenance of indexed knowledge that failed", ["task"]
)
DOCUMENTS_PROCESSED = Counter(
    "knowledge_documents_processed_total", "Documents finished by the worker", ["result"]
)
INDEXING_STAGE = Histogram(
    "knowledge_indexing_stage_seconds",
    "Indexing stage duration",
    ["stage"],
    buckets=(0.1, 0.5, 1, 5, 15, 30, 60, 120, 300, 600),
)
OCR_READINGS = Counter(
    "knowledge_ocr_readings_total", "Readings of pages by what each was for", ["reason"]
)

RATE_LIMITED = Counter("knowledge_rate_limited_total", "Requests rejected by a limit", ["scope"])
LOGIN_FAILURES = Counter("knowledge_login_failures_total", "Failed logins")

# Known label values start at zero, so rate() and increase() count each series' first event.
for status in ("completed", "refused", "failed"):
    CHAT_ANSWERS.labels(status)
for effort in ("low", "medium", "high", "none"):
    CHAT_FIRST_TOKEN.labels(effort)
    CHAT_ANSWER.labels(effort)
for rating in ("up", "down"):
    CHAT_FEEDBACK.labels(rating)
for purpose in CALLED:
    LLM_CALL.labels(purpose)
    LLM_COST.labels(purpose)
    for direction in ("input", "output"):
        LLM_TOKENS.labels(purpose, direction)
    for kind in ("budget", "rate_limit", "server", "timeout", "refused", "other"):
        LLM_ERRORS.labels(purpose, kind)
for result in ("indexed", "failed"):
    DOCUMENTS_PROCESSED.labels(result)
for stage in (
    "ocr",
    "parse",
    "tables",
    "summarize",
    "chunk",
    "embed",
    "extract",
    "split",
    "merge",
    "write",
    "suggest",
    "compare",
    "conflicts",
    "finalize",
):
    INDEXING_STAGE.labels(stage)
for scope in ("login", "chat", "file_link", "other", "daily_cost"):
    RATE_LIMITED.labels(scope)
