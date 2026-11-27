"""One chat answer as Server-Sent Events, from the guard through the graph run to saving it."""

import asyncio
import contextvars
import logging
import time
from collections.abc import AsyncIterator
from contextlib import aclosing, suppress
from uuid import uuid4

from bson import ObjectId

from knowledge_assistant import tracing
from knowledge_assistant.chat import guard
from knowledge_assistant.chat.citations import MARKER, build_citations, drop_invalid_markers
from knowledge_assistant.chat.coverage import check_coverage
from knowledge_assistant.chat.graph import graph
from knowledge_assistant.chat.lock import keep_answer_lock, release_answer_lock
from knowledge_assistant.chat.lock import while_locked as _while_locked
from knowledge_assistant.chat.sse import next_event, sse
from knowledge_assistant.chat.titles import DEFAULT_TITLE, TITLE_CHARS, retitle
from knowledge_assistant.clients.llm import is_budget_error
from knowledge_assistant.clients.mongo import chatrooms, messages
from knowledge_assistant.documents.citations import citation_out
from knowledge_assistant.metrics import CHAT_ANSWER, CHAT_ANSWERS, CHAT_FIRST_TOKEN, CHAT_STREAMS
from knowledge_assistant.personal_memory.service import personal_memory
from knowledge_assistant.shared.tasks import finish
from knowledge_assistant.shared.time import now
from knowledge_assistant.spaces.questions import next_questions
from knowledge_assistant.usage.tracker import UsageTracker
from knowledge_assistant.visualizations import figures
from knowledge_assistant.visualizations import service as visuals
from knowledge_assistant.visualizations.figures import FIGURE_TYPE
from knowledge_assistant.visualizations.generate import answer_for_review, evidence

logger = logging.getLogger(__name__)

TITLE_WAIT_SECONDS = 5


UNSAVED = {"code": "UPSTREAM_ERROR", "message": "The answer could not be saved. Try again."}


def failure(error: Exception) -> dict:
    """The `error` event for a failed answer, with its own code for a spent LLM budget."""
    if is_budget_error(error):
        return {
            "code": "LLM_BUDGET_EXCEEDED",
            "message": "The assistant has used up its LLM budget. Contact an admin.",
        }
    return {"code": "UPSTREAM_ERROR", "message": "The answer failed. Try again."}


_background: set[asyncio.Task] = set()


def shown_sources(visualization: dict, prose: str, sources: list[dict]) -> list[dict]:
    """The sources a view keeps: those the prose cites and the view draws or marks."""
    used = {int(n) for n in MARKER.findall(prose)}
    activities = visualization.get("activities", [])
    figure = next((item for item in activities if item["activityType"] == FIGURE_TYPE), None)
    if figure:
        used.update(figures.cited(figure["content"]))
    else:
        html = " ".join(part for item in activities for part in item["content"].get("html", []))
        marked = {int(n) for n in MARKER.findall(html)}
        # An interface that marks no source drew on all of them.
        used = used | marked if marked else {source["n"] for source in sources}
    return [source for source in sources if source["n"] in used]


def _finished(task: asyncio.Task) -> None:
    _background.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.error("Follow-up work after an answer failed", exc_info=task.exception())


def _in_background(work: object) -> None:
    task = asyncio.ensure_future(work)
    _background.add(task)
    task.add_done_callback(_finished)


async def drain_background(timeout: float) -> None:
    """Waits up to `timeout` for follow-up work, including new work, then cancels the rest."""
    with suppress(TimeoutError):
        async with asyncio.timeout(timeout):
            while _background:
                await asyncio.wait(set(_background))
    left = set(_background)
    for task in left:
        task.cancel()
    await asyncio.gather(*left, return_exceptions=True)


async def _title(task: asyncio.Task | None) -> str | None:
    """The new title, or None when none was due or it didn't arrive in time."""
    if task is None:
        return None
    try:
        return await asyncio.wait_for(task, TITLE_WAIT_SECONDS)
    except Exception:
        logger.warning("Titling the chat failed", exc_info=True)
        return None


async def _locked_events(
    events: AsyncIterator[dict], keeper: asyncio.Task[None]
) -> AsyncIterator[dict]:
    # Every step runs in one context, so later steps see what earlier ones entered.
    context = contextvars.copy_context()
    async with aclosing(events):
        while True:
            try:
                yield await _while_locked(next_event(events), keeper, context)
            except StopAsyncIteration:
                return


class AnswerRun:
    """State of one answer while it streams, saved when the stream ends."""

    def __init__(
        self, chatroom: dict, user: dict, question: str, effort_override: str | None
    ) -> None:
        self.chatroom = chatroom
        self.user = user
        self.question = question
        # The run request as the client sent it, which a replay of its run ID must repeat.
        self.request: dict = {}
        # The question as the analysis rewrote it to stand on its own, once the graph has run.
        self.standalone: str | None = None
        self.answer = ""
        # Guard refusals are excluded from knowledge-gap insights.
        self.guarded = False
        # A canned guard reply, which no model call produced.
        self.canned = False
        self.effort_override = effort_override
        self.effort: str | None = None
        self.started = time.perf_counter()
        self.first_token_at: float | None = None
        self.parts: list[str] = []
        self.body_parts: list[dict] = []
        # Figure activities shown as placeholders, which get their content once the answer is saved.
        self.placeholders: list[str] = []
        # The figure kind each placeholder promised, which a refusal keeps.
        self.placeholder_kinds: dict[str, str] = {}
        self.ui_available = False
        self.renderers: list[str] = []
        self.tool_call_ids: list[str] = []
        self.run_id: str | None = None
        self.user_message_id: str | None = None
        self.sources: list[dict] = []
        self.status = "failed"
        self.language = "en"
        self.trace_id: str | None = None
        self.tracker = UsageTracker()
        self.learn_memory = False
        self.memory_only = False
        self.visualization_target: str | None = None
        self.visualization_requested = False
        self.activity_target: str | None = None
        self.visualization: dict | None = None
        self.visualization_context: dict | None = None
        # The kept view's stored fields, or the reason it was dropped.
        self.visual: dict = {}

    def token(self, text: str) -> dict:
        if self.first_token_at is None:
            self.first_token_at = time.perf_counter()
            CHAT_FIRST_TOKEN.labels(self.effort or "none").observe(
                self.first_token_at - self.started
            )
        self.parts.append(text)
        if not self.body_parts or self.body_parts[-1]["type"] != "text":
            self.body_parts.append({"type": "text", "id": str(uuid4()), "text": ""})
        self.body_parts[-1]["text"] += text
        return {"event": "token", "data": {"text": text, "id": self.body_parts[-1]["id"]}}

    async def graph_events(self) -> AsyncIterator[dict]:
        saved = await personal_memory.recall(self.user, self.question)
        state = {
            "question": self.question,
            "context_memory": self.chatroom["memory"],
            "current_message_id": self.user_message_id,
            "space_ids": self.chatroom["space_ids"],
            "document_ids": [d["id"] for d in self.chatroom.get("documents", [])] or None,
            "document_names": [d["filename"] for d in self.chatroom.get("documents", [])] or None,
            "effort_override": self.effort_override,
            "visualization_requested": self.visualization_requested,
            "user": {"_id": self.user["_id"]},
            "chatroom_id": str(self.chatroom["_id"]),
            "saved_memories": saved,
            "ui_available": self.ui_available,
            "renderers": self.renderers,
            "visualization_target": self.visualization_target,
            "visualization_context": self.visualization_context,
        }
        tags = {
            "user_id": str(self.user["_id"]),
            "chatroom_id": str(self.chatroom["_id"]),
            "space_ids": ",".join(self.chatroom["space_ids"]),
        }
        final: dict = {}
        with tracing.chat_trace(self.question, tags) as span:
            self.trace_id = span.trace_id if span else None
            async for mode, chunk in graph.astream(
                state,
                stream_mode=["custom", "values"],
                config={"callbacks": [self.tracker]},
            ):
                if mode == "custom" and chunk["event"] == "token":
                    yield self.token(chunk["data"]["text"])
                elif mode == "custom":
                    self.effort = chunk["data"].get("effort", self.effort)
                    if chunk["event"] == "protocol" and chunk["data"]["type"] == "TOOL_CALL_START":
                        self.body_parts.append(
                            {"type": "activity", "id": chunk["data"]["toolCallId"] + "-activity"}
                        )
                    elif chunk["event"] == "protocol" and chunk["data"]["type"] == (
                        "ACTIVITY_SNAPSHOT"
                    ):
                        # A figure's placeholder holds its place in the answer's order.
                        activity_id = chunk["data"]["messageId"]
                        self.body_parts.append({"type": "activity", "id": activity_id})
                        self.placeholders.append(activity_id)
                        kind = chunk["data"].get("content", {}).get("kind", "bar")
                        self.placeholder_kinds[activity_id] = kind
                    yield chunk
                elif mode == "values":
                    final = chunk
            analysis = final.get("analysis")
            # Judges score completed knowledge answers, whose groundedness a search supports.
            tracing.tag_trace(
                {
                    "status": final.get("status", "failed"),
                    "intent": analysis.intent if analysis else "none",
                    **({"reasoning_effort": self.effort} if self.effort else {}),
                }
            )
            if span:
                span.set_outputs(answer_for_review("".join(self.parts), final.get("visualization")))
        self.status = final.get("status", "failed")
        self.guarded = final.get("guarded", False)
        self.sources = final.get("sources", [])
        self.visualization = final.get("visualization")
        self.tool_call_ids = final.get("tool_call_ids", [])
        self.visualization_context = final.get("visualization_context")
        self.visualization_target = final.get("visualization_target", self.visualization_target)
        if analysis := final.get("analysis"):
            self.language = analysis.language
            self.standalone = analysis.question
            self.memory_only = analysis.intent == "memory"
            self.learn_memory = analysis.learn_memory and analysis.memory_action == "none"

    async def next_questions(self, citations: list[dict]) -> list[str]:
        """Questions to ask next from the cited documents, or none when picking them fails."""
        if self.status != "completed" or not citations:
            return []
        try:
            found = messages.find(
                {"chatroom_id": self.chatroom["_id"], "role": "user"}, {"content": 1}
            )
            try:
                return await next_questions(
                    citations, (message["content"] async for message in found), self.language
                )
            finally:
                await found.close()
        except Exception:
            logger.warning("Picking the next questions failed", exc_info=True)
            return []

    async def check_visual(self) -> None:
        """Keeps the generated view only while the room still allows every document it shows."""
        if self.status != "completed" or not self.visualization:
            return
        figure = next(
            (
                item
                for item in self.visualization.get("activities", [])
                if item["activityType"] == FIGURE_TYPE
            ),
            None,
        )
        if figure and figure["content"]["status"] != "ready":
            self.visualization = None
            self.visual = {"visualization_error": figure["content"].get("note")}
            return
        # A room deleted meanwhile still matches, so its answer and usage are saved.
        room = await chatrooms.find_one({"_id": self.chatroom["_id"], "user_id": self.user["_id"]})
        # A view keeps only the sources it uses, so others can be withdrawn.
        sources = shown_sources(self.visualization, "".join(self.parts), evidence(self.sources))
        if (
            room is None
            or await visuals.active_sources({"visualization_sources": sources}, room) != sources
        ):
            self.visualization = None
            self.visual = {"visualization_error": "The document evidence changed. Try again."}
            return
        self.visual = {
            "visualization": visuals.stored(self.visualization, sources),
            "visualization_sources": sources,
            "visualization_parent_id": self.visualization_target,
            "visualization_parent_activity_id": self.activity_target
            if self.visualization_target
            else None,
            # An edit joins its parent's family, and a new view starts its own.
            "visualization_root_id": self.visualization_context["root_id"]
            if self.visualization_target and self.visualization_context
            else None,
        }

    def citations(self) -> list[dict]:
        """The sources the text cites, or those a kept view shows."""
        if self.visual.get("visualization"):
            shown = self.visual.get("visualization_sources", [])
            return build_citations(" ".join(f"[{source['n']}]" for source in shown), self.sources)
        return build_citations("".join(self.parts), self.sources)

    def figure_events(self) -> list[dict]:
        """Each figure placeholder's final snapshot, sent once the answer is saved."""
        kept = {
            item["id"]: item for item in self.visual.get("visualization", {}).get("activities", [])
        }
        note = self.visual.get("visualization_error") or "The figure could not be drawn."
        return [
            {
                "event": "protocol",
                "data": {
                    "type": "ACTIVITY_SNAPSHOT",
                    "messageId": activity_id,
                    "activityType": FIGURE_TYPE,
                    "content": kept[activity_id]["content"]
                    if activity_id in kept
                    else figures.refused(note, self.placeholder_kinds.get(activity_id, "bar")),
                },
            }
            for activity_id in self.placeholders
        ]

    async def save(self, title: str | None) -> str:
        if self.status != "completed":
            self.visualization = None
            self.visual = {}
        answer = drop_invalid_markers("".join(self.parts), len(self.sources))
        citations = self.citations()
        usage = self.tracker.totals()
        finished = time.perf_counter()
        first_token = self.first_token_at or finished
        self.answer = answer_for_review(answer, self.visualization)
        parts = [
            {**part, "text": drop_invalid_markers(part["text"], len(self.sources))}
            if part["type"] == "text"
            else part
            for part in self.body_parts
            if part["type"] == "text" or self.visual.get("visualization")
        ]
        message_id = ObjectId()
        if self.visual.get("visualization") and not self.visual.get("visualization_root_id"):
            self.visual["visualization_root_id"] = str(message_id)
        await messages.insert_one(
            {
                "_id": message_id,
                **self.visual,
                "parts": parts,
                "run_id": self.run_id,
                # The question this answers, which the client confirms the saved answer by.
                "user_message_id": self.user_message_id,
                "request": self.request,
                "tool_call_ids": self.tool_call_ids,
                "chatroom_id": self.chatroom["_id"],
                "user_id": self.user["_id"],
                "role": "assistant",
                "content": answer,
                "question": self.question,
                "standalone": self.standalone,
                "guarded": self.guarded,
                "created_at": now(),
                "status": self.status,
                "space_ids": self.chatroom["space_ids"],
                "language": self.language,
                "citations": citations,
                "suggestions": await self.next_questions(citations),
                "usage": usage,
                "latency": {
                    "first_token_ms": round((first_token - self.started) * 1000),
                    "total_ms": round((finished - self.started) * 1000),
                },
                "feedback": None,
                "reasoning_effort": self.effort,
                "trace_id": self.trace_id,
            }
        )
        updates: dict = {"updated_at": now(), "last_message_at": now()}
        await chatrooms.update_one(
            {"_id": self.chatroom["_id"]},
            {
                "$set": updates,
                "$inc": {f"usage.{key}": value for key, value in usage.items()},
            },
        )
        CHAT_ANSWERS.labels(self.status).inc()
        CHAT_ANSWER.labels(self.effort or "none").observe(finished - self.started)
        if self.chatroom["title_source"] == "auto":
            candidate = title
            if not candidate and self.chatroom["title"] == DEFAULT_TITLE:
                candidate = self.question.strip()[:TITLE_CHARS]
            if candidate:
                try:
                    await chatrooms.update_one(
                        {
                            "_id": self.chatroom["_id"],
                            "title_source": "auto",
                            "title": self.chatroom["title"],
                        },
                        {"$set": {"title": candidate}},
                    )
                except Exception:
                    logger.warning("Saving the chat title failed", exc_info=True)
        return str(message_id)


async def answer_data(
    chatroom: dict,
    user: dict,
    question: str,
    lock: str,
    effort_override: str | None = None,
    visualization_target: str | None = None,
    ui_available: bool = False,
    run_id: str | None = None,
    activity_target: str | None = None,
    visualization_requested: bool = False,
    visualization_context: dict | None = None,
    renderers: list[str] | None = None,
) -> AsyncIterator[dict]:
    """Streams one answer's events, holding the chat's answer lock until the answer is saved."""
    run = AnswerRun(chatroom, user, question, effort_override)
    run.request = {
        "visualization_id": visualization_target,
        "visualization_activity_id": activity_target,
        "visualization_requested": visualization_requested,
    }
    run.visualization_target = visualization_target
    run.activity_target = activity_target
    run.visualization_context = visualization_context
    run.ui_available = ui_available
    run.renderers = renderers or []
    run.run_id = run_id
    run.visualization_requested = visualization_requested
    scope = [*chatroom["space_ids"], *(d["id"] for d in chatroom.get("documents", []))]
    view = f"{visualization_target or ''}/{activity_target or ''}"
    variant = guard.variant(effort_override, visualization_requested, scope, view)
    user_message_id = ""
    title_task: asyncio.Task | None = None
    title: str | None = None
    keeper = asyncio.create_task(keep_answer_lock(chatroom["_id"], lock))
    CHAT_STREAMS.inc()
    try:
        inserted = await messages.insert_one(
            {
                "chatroom_id": chatroom["_id"],
                "user_id": user["_id"],
                "role": "user",
                "content": question,
                "created_at": now(),
            }
        )
        user_message_id = str(inserted.inserted_id)
        run.user_message_id = user_message_id
        yield accepted(user_message_id)
        canned = guard.format_problem(question) or await guard.repeat_problem(
            chatroom["_id"], question, variant
        )
        if canned:
            run.status = "refused"
            run.guarded = run.canned = True
            yield run.token(canned)
        else:
            current = None if chatroom["title"] == DEFAULT_TITLE else chatroom["title"]
            title_task = asyncio.create_task(
                _while_locked(retitle(chatroom, current, run.tracker), keeper)
            )
            async for event in _locked_events(run.graph_events(), keeper):
                yield event
            await _while_locked(run.check_visual(), keeper)
            citations = run.citations()
            if citations:
                yield {
                    "event": "citations",
                    "data": {"citations": [citation_out(c) for c in citations]},
                }
        title = await _while_locked(_title(title_task), keeper)
    except asyncio.CancelledError:
        run.status = "failed"
        raise
    except Exception as error:
        logger.exception("Chat answer failed")
        run.status = "failed"
        if title_task is not None:
            title_task.cancel()
            await asyncio.gather(title_task, return_exceptions=True)
        yield {"event": "error", "data": failure(error)}
    finally:
        try:
            # Partial answers and usage persist through client cancellation.
            message_id = await _saved(run, title, title_task, keeper, chatroom["_id"], lock)
            if message_id:
                await _after_answer(run, chatroom, user, message_id, variant)
        finally:
            CHAT_STREAMS.dec()
    for event in run.figure_events():
        yield event
    if not message_id:
        yield {"event": "error", "data": UNSAVED}
    yield finished(user_message_id, message_id, run.status)


async def _live(chatroom_id: ObjectId) -> bool:
    return (
        await chatrooms.find_one({"_id": chatroom_id, "deleted_at": None}, {"_id": 1}) is not None
    )


async def _saved(
    run: AnswerRun,
    title: str | None,
    title_task: asyncio.Task | None,
    keeper: asyncio.Task,
    chatroom_id: ObjectId,
    lock: str,
) -> str:
    """The saved answer's ID, or an empty one with the run failed and its figure refused."""
    try:
        return await finish(_close(run, title, title_task, keeper, chatroom_id, lock))
    except Exception:
        logger.exception("Saving the chat answer failed")
        run.status = "failed"
        run.visual = {"visualization_error": "The answer could not be saved."}
        return ""


async def _close(
    run: AnswerRun,
    title: str | None,
    title_task: asyncio.Task | None,
    keeper: asyncio.Task,
    chatroom_id: ObjectId,
    lock: str,
) -> str:
    """Saves the answer and releases the chat's lock, the work an ended stream must finish."""
    try:
        if title_task is not None and not title_task.done():
            title_task.cancel()
            await asyncio.gather(title_task, return_exceptions=True)
        if keeper.done():
            run.status = "failed"
        return await run.save(title)
    finally:
        keeper.cancel()
        await asyncio.gather(keeper, return_exceptions=True)
        await release_answer_lock(chatroom_id, lock)


async def _after_answer(
    run: AnswerRun, chatroom: dict, user: dict, message_id: str, variant: str
) -> None:
    """Counts an answered or refused question, then schedules memory learning and coverage."""
    if run.status == "failed" or run.canned:
        return
    try:
        await guard.record_answer(chatroom["_id"], run.question, variant)
        # A chat deleted while it answered teaches no saved memory.
        if run.status == "completed" and run.learn_memory and await _live(chatroom["_id"]):
            await personal_memory.schedule(message_id, user, run.question, chatroom["_id"])
    except Exception:
        logger.exception("Recording the answer's follow-up work failed")
    if run.status == "completed" and not run.memory_only:
        question = run.standalone or run.question
        # run.answer is the answer as reviewers read it, with its view source once.
        checked = check_coverage(chatroom["_id"], ObjectId(message_id), question, run.answer)
        _in_background(checked)


def accepted(user_message_id: str) -> dict:
    """The event that names the saved question an answer is for."""
    return {"event": "accepted", "data": {"user_message_id": user_message_id}}


def finished(user_message_id: str, message_id: str, status: str) -> dict:
    """The event that ends an answer, live or replayed: its question, its answer and status."""
    data = {"user_message_id": user_message_id, "message_id": message_id, "status": status}
    return {"event": "done", "data": data}


async def answer_events(
    chatroom: dict,
    user: dict,
    question: str,
    lock: str,
    effort_override: str | None = None,
    visualization_target: str | None = None,
    activity_target: str | None = None,
    visualization_requested: bool = False,
    visualization_context: dict | None = None,
) -> AsyncIterator[str]:
    async with aclosing(
        answer_data(
            chatroom,
            user,
            question,
            lock,
            effort_override,
            visualization_target,
            activity_target=activity_target,
            visualization_requested=visualization_requested,
            visualization_context=visualization_context,
        )
    ) as source:
        async for item in source:
            yield sse(item["event"], item["data"])
