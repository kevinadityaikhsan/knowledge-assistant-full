"""Answer routes: a question to a chat over named SSE or AG-UI, admission and replay."""

from collections.abc import AsyncIterator
from contextlib import aclosing
from functools import partial
from typing import Annotated, Literal

from ag_ui.core import RunAgentInput
from bson import ObjectId
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from starlette.types import Receive, Scope, Send

from knowledge_assistant.auth import rate_limit
from knowledge_assistant.auth.deps import CurrentUser
from knowledge_assistant.chat.agui import events as agui_events
from knowledge_assistant.chat.lock import acquire_answer_lock, release_answer_lock
from knowledge_assistant.chat.proof import proof
from knowledge_assistant.chat.sse import SSE_HEADERS, with_heartbeat
from knowledge_assistant.chat.stream import accepted, answer_data, answer_events, finished
from knowledge_assistant.chatrooms.service import completed_answer, get_owned_chatroom
from knowledge_assistant.clients.mongo import messages
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.tasks import finish
from knowledge_assistant.usage.totals import check_daily_cap
from knowledge_assistant.visualizations import service as visuals
from knowledge_assistant.visualizations.models import UI_TOOL

router = APIRouter(tags=["chatrooms"])


class MessageCreate(BaseModel):
    content: str = Field(max_length=10_000)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    visualization_id: str | None = Field(None, pattern=r"^[0-9a-f]{24}$")
    visualization_activity_id: str | None = Field(None, min_length=1, max_length=150)
    visualization_requested: StrictBool = False


class RunOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    visualization_id: str | None = Field(None, pattern=r"^[0-9a-f]{24}$")
    visualization_activity_id: str | None = Field(None, min_length=1, max_length=150)
    visualization_requested: StrictBool = False


@router.post("/chatrooms/{chatroom_id}/messages")
async def send_message(
    chatroom_id: str, body: MessageCreate, user: CurrentUser
) -> StreamingResponse:
    return await answer_response(chatroom_id, body, user)


class ProofRequest(BaseModel):
    source: int = Field(ge=1, description="The number of one of the answer's sources.")
    claims: list[Annotated[str, Field(min_length=1, max_length=4_000)]] = Field(
        min_length=1, max_length=20, description="The answer's own words that cite the source."
    )


@router.post("/messages/{message_id}/proof")
async def answer_proof(message_id: str, body: ProofRequest, user: CurrentUser) -> dict:
    """The source's sentences that state what the claims say, for marking them on its page."""
    await rate_limit.hit("proof", str(user["_id"]), 60, 60)
    answer = await completed_answer(message_id, user)
    if any(claim not in answer["content"] for claim in body.claims):
        raise ApiError(422, "BAD_REQUEST", "The claims are not in this answer.")
    return {"quotes": await proof(answer, body.source, body.claims)}


@router.post("/agent/run")
async def run_agent(body: RunAgentInput, user: CurrentUser) -> StreamingResponse:
    if (
        not 1 <= len(body.run_id) <= 128
        or not body.messages
        or len(body.messages) > 100
        or len(body.model_dump_json()) > 300_000
        or body.resume
        or body.state not in (None, {})
    ):
        raise ApiError(422, "BAD_REQUEST", "The run input is invalid.")
    if body.messages[-1].role == "tool":
        return await acknowledge(body, user)
    if body.messages[-1].role != "user" or not isinstance(body.messages[-1].content, str):
        raise ApiError(422, "BAD_REQUEST", "End the run input with a user text message.")
    # The client's tools only say it renders interactive answers, and its context is never used.
    if len(body.tools or []) > 1 or any(tool.name != UI_TOOL["name"] for tool in body.tools or []):
        raise ApiError(422, "BAD_REQUEST", "The frontend tools are invalid.")
    try:
        props = body.forwarded_props or {}
        if not isinstance(props, dict):
            raise TypeError("Run options must be an object.")
        options = RunOptions.model_validate(
            {
                key: props[key]
                for key in (
                    "reasoning_effort",
                    "visualization_id",
                    "visualization_activity_id",
                    "visualization_requested",
                )
                if key in props
            }
        )
        message = MessageCreate(content=body.messages[-1].content, **options.model_dump())
    except (TypeError, ValidationError):
        raise ApiError(422, "BAD_REQUEST", "The message or run options are invalid.") from None
    return await answer_response(body.thread_id, message, user, body)


async def acknowledge(body: RunAgentInput, user: dict) -> StreamingResponse:
    room = await get_owned_chatroom(body.thread_id, user)
    results = []
    for message in reversed(body.messages):
        if message.role != "tool":
            break
        results.append(message)
    call_ids = [message.tool_call_id for message in results]
    saved = await messages.find_one(
        {
            "chatroom_id": room["_id"],
            "user_id": user["_id"],
            "role": "assistant",
            "tool_call_ids": {"$all": call_ids},
            "status": "completed",
        }
    )
    if saved is None or set(call_ids) != set(saved.get("tool_call_ids", [])):
        raise ApiError(422, "BAD_REQUEST", "The UI acknowledgement does not match a saved answer.")

    async def source() -> AsyncIterator[dict]:
        yield finished(saved["user_message_id"], str(saved["_id"]), saved["status"])

    return StreamingResponse(
        agui_events(source(), body.thread_id, body.run_id),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


async def answer_response(
    chatroom_id: str,
    body: MessageCreate,
    user: dict,
    run: RunAgentInput | None = None,
) -> StreamingResponse:
    chatroom = await get_owned_chatroom(chatroom_id, user)
    if body.visualization_activity_id and not body.visualization_id:
        raise ApiError(422, "BAD_REQUEST", "Select the saved view that owns this activity.")
    if replay := await saved_response(chatroom, user, body, run):
        return replay
    # A selected view is checked before the stream starts, so its errors are plain responses.
    await selected_view(chatroom, user, body)
    await rate_limit.hit("chat", str(user["_id"]), 10, 60)
    # shortcut: answers in different chats can pass the cap together, so reserve spend if exact.
    await check_daily_cap(user)
    lock = await acquire_answer_lock(chatroom["_id"])
    if lock is None:
        raise ApiError(
            409, "MESSAGE_IN_PROGRESS", "An answer is still being written in this chatroom."
        )
    try:
        # The answer, or the replay of a saved one, uses the chat as it is once it holds the chat.
        chatroom = await get_owned_chatroom(chatroom_id, user)
        replay = await saved_response(chatroom, user, body, run)
        if replay is None:
            visual = await selected_view(chatroom, user, body)
    except BaseException:
        await finish(release_answer_lock(chatroom["_id"], lock))
        raise
    if replay:
        await finish(release_answer_lock(chatroom["_id"], lock))
        return replay
    if run is None:
        source = answer_events(
            chatroom,
            user,
            body.content,
            lock,
            body.reasoning_effort,
            body.visualization_id,
            body.visualization_activity_id,
            body.visualization_requested,
            visual,
        )
    else:
        source = agui_events(
            answer_data(
                chatroom,
                user,
                body.content,
                lock,
                body.reasoning_effort,
                body.visualization_id,
                bool(run.tools),
                run.run_id,
                body.visualization_activity_id,
                body.visualization_requested,
                visual,
            ),
            chatroom_id,
            run.run_id,
        )
    return AnswerResponse(source, chatroom["_id"], lock)


async def selected_view(chatroom: dict, user: dict, body: MessageCreate) -> dict | None:
    """The view the question adjusts, or else the chat's latest view a follow-up may change."""
    if not body.visualization_id:
        return await visuals.context(chatroom, user, None)
    visual = await visuals.context(
        chatroom, user, body.visualization_id, body.visualization_activity_id
    )
    if visual is None:
        raise not_found()
    return visual


class AnswerResponse(StreamingResponse):
    """An answer stream that releases its chat's lock when the client leaves before it starts."""

    def __init__(self, source: AsyncIterator[str], chatroom_id: ObjectId, lock: str) -> None:
        self.started = False
        self.release = partial(release_answer_lock, chatroom_id, lock)

        async def tracked() -> AsyncIterator[str]:
            self.started = True
            async with aclosing(source) as events:
                async for item in events:
                    yield item

        super().__init__(
            with_heartbeat(tracked()), media_type="text/event-stream", headers=SSE_HEADERS
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Closing a stream its client left saves the answer and releases the lock at once.
            await finish(self._close())

    async def _close(self) -> None:
        await self.body_iterator.aclose()
        if not self.started:
            await self.release()


async def saved_response(
    room: dict, user: dict, body: MessageCreate, run: RunAgentInput | None
) -> StreamingResponse | None:
    if run is None:
        return None
    saved = await messages.find_one(
        {
            "chatroom_id": room["_id"],
            "user_id": user["_id"],
            "role": "assistant",
            "run_id": run.run_id,
        }
    )
    if saved is None:
        return None
    request = {
        "visualization_id": body.visualization_id,
        "visualization_activity_id": body.visualization_activity_id,
        "visualization_requested": body.visualization_requested,
    }
    if saved["question"] != body.content or saved.get("request") != request:
        raise ApiError(409, "RUN_CHANGED", "This run ID belongs to another request.")
    eligible = await visuals.active_sources(saved, room) == saved.get("visualization_sources", [])

    async def source() -> AsyncIterator[dict]:
        yield accepted(saved["user_message_id"])
        activities = {
            item["id"]: item for item in saved.get("visualization", {}).get("activities", [])
        }
        for part in saved.get("parts", []):
            if part["type"] == "text":
                yield {"event": "token", "data": {"id": part["id"], "text": part["text"]}}
            elif eligible and part["id"] in activities:
                item = activities[part["id"]]
                yield {
                    "event": "protocol",
                    "data": {
                        "type": "ACTIVITY_SNAPSHOT",
                        "messageId": item["id"],
                        "activityType": item["activityType"],
                        "content": item["content"],
                    },
                }
        if saved["status"] == "failed":
            yield {
                "event": "error",
                "data": {"code": "UPSTREAM_ERROR", "message": "The answer failed."},
            }
        yield finished(saved["user_message_id"], str(saved["_id"]), saved["status"])

    return StreamingResponse(
        with_heartbeat(agui_events(source(), run.thread_id, run.run_id)),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
