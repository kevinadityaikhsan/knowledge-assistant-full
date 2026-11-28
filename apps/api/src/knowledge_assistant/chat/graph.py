"""The chat graph that answers from document evidence, the document catalog or saved memory."""

import asyncio
import logging
from collections import Counter
from typing import TypedDict

from bson import ObjectId
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from knowledge_assistant.chat.analysis import Analysis, Effort, analyze_question, saved_memories
from knowledge_assistant.chat.evidence import refine_search, review_evidence
from knowledge_assistant.chat.generation import respond
from knowledge_assistant.chat.memory import recall
from knowledge_assistant.chat.prompts import (
    CATALOG_SYSTEM,
    GENERATE_SYSTEM,
    GUARD_REFUSALS,
    LANGUAGES,
    REFUSALS,
    format_sources,
)
from knowledge_assistant.personal_memory.service import personal_memory
from knowledge_assistant.retrieval.catalog import catalog_sources, space_counts
from knowledge_assistant.retrieval.search import search
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.spaces.catalog import space_catalog
from knowledge_assistant.tables.agent import brief, discover
from knowledge_assistant.tables.passages import extract_tables
from knowledge_assistant.visualizations import service as visuals

logger = logging.getLogger(__name__)


class ChatState(TypedDict, total=False):
    question: str
    memory: str
    history: list[tuple[str, str]]
    context_memory: dict
    current_message_id: str | None
    space_ids: list[str]
    space_names: dict[str, str]
    document_ids: list[str] | None
    document_names: list[str] | None
    effort_override: Effort | None
    visualization_requested: bool
    analysis: Analysis
    sources: list[dict]
    available_tables: list[dict]
    table_candidates: dict
    passage_tables: dict
    table_error: str | None
    retrieval_attempts: int
    retry_retrieval: bool
    counts: dict[str, int]
    reasoning_effort: Effort
    answer: str
    status: str
    guarded: bool
    user: dict
    chatroom_id: str
    saved_memories: list[dict]
    memory_result: str
    visualization_target: str | None
    visualization_context: dict | None
    latest_visual_context: dict | None
    has_prior_visual: bool
    current_visual: dict | None
    visualization: dict | None
    # The client renders visuals and diagrams.
    ui_available: bool
    query_results: dict[str, dict]
    tool_call_ids: list[str]


def _space_names(space_ids: list[str], names: dict[str, str]) -> str:
    return ", ".join(names.get(space_id, space_id) for space_id in space_ids)


def _counts(counts: dict[str, int], space_ids: list[str], names: dict[str, str]) -> str:
    return "; ".join(
        f"{names.get(space_id, space_id)} {n}"
        + ("" if space_id in space_ids else " (not searched in this chat)")
        for space_id, n in counts.items()
    )


def _visual_state(ctx: dict | None) -> dict | None:
    acts = (ctx or {}).get("visualization", {}).get("activities") or []
    state = acts[0].get("content", {}).get("state") if acts else None
    return state if isinstance(state, dict) else None


async def prepare(state: ChatState) -> dict:
    write = get_stream_writer()
    memory, history = await recall(
        {"_id": ObjectId(state["chatroom_id"]), "memory": state["context_memory"]},
        ObjectId(state["current_message_id"]) if state.get("current_message_id") else None,
        lambda count: write(
            {
                "event": "status",
                "data": {
                    "step": "compacting",
                    "estimated_tokens": count,
                    "threshold": settings.chat_compaction_tokens,
                },
            }
        ),
    )
    latest_ctx = state.get("visualization_context")
    if latest_ctx is None and history and state.get("chatroom_id") and state.get("user"):
        room_stub = {
            "_id": ObjectId(state["chatroom_id"]),
            "space_ids": state["space_ids"],
            "documents": [{"id": i} for i in (state.get("document_ids") or [])],
        }
        latest_ctx = await visuals.context(room_stub, state["user"], target=None)
    return {
        "memory": memory,
        "history": history,
        "has_prior_visual": latest_ctx is not None,
        "latest_visual_context": latest_ctx,
        "space_names": {key: entry["name"] for key, entry in (await space_catalog()).items()},
    }


async def analyze(state: ChatState) -> dict:
    get_stream_writer()({"event": "status", "data": {"step": "analyzing"}})
    analysis = await analyze_question(state)
    if analysis.intent == "memory" and analysis.memory_action == "none":
        analysis = analysis.model_copy(update={"memory_action": "list"})
    result: dict = {"analysis": analysis}
    if analysis.intent != "knowledge":
        result.update(visualization_target=None, visualization_context=None, current_visual=None)
    elif analysis.follows_visual:
        ctx = state.get("visualization_context") or state.get("latest_visual_context")
        if ctx is not None:
            result.update(
                visualization_target=ctx["id"],
                visualization_context=ctx,
                current_visual=_visual_state(ctx),
            )
    else:
        result.update(visualization_target=None, visualization_context=None, current_visual=None)
    if analysis.in_scope and not analysis.unsafe and analysis.memory_action != "none":
        result["memory_result"] = await manage(state, analysis)
        if analysis.memory_action == "clear":
            result["saved_memories"] = []
        elif analysis.memory_action == "forget":
            result["saved_memories"] = [
                record
                for record in state.get("saved_memories", [])
                if record["id"] not in analysis.memory_ids
            ]
    return result


async def manage(state: ChatState, analysis: Analysis) -> str:
    user = state["user"]
    user_id = str(user["_id"])
    action = analysis.memory_action
    identifiers = {record["id"] for record in state.get("saved_memories", [])}
    if action in ("forget", "update") and (
        not analysis.memory_ids or not set(analysis.memory_ids) <= identifiers
    ):
        return "Select the saved memory to change on the Saved memories page."
    try:
        if action == "remember" and analysis.memory_text.strip():
            await personal_memory.save(user, analysis.memory_text, state["chatroom_id"])
        elif action == "clear":
            await personal_memory.forget(user_id)
        elif action == "forget":
            for identifier in analysis.memory_ids:
                await personal_memory.forget(user_id, memory_id=identifier)
        elif action == "update" and len(analysis.memory_ids) == 1 and analysis.memory_text.strip():
            await personal_memory.edit(user_id, analysis.memory_ids[0], analysis.memory_text)
        elif action == "list":
            records = await personal_memory.listing(user_id)
            return (
                "\n".join(f"- {record['memory']}" for record in records[:20])
                or "You have no saved memories."
            )
        else:
            return "Manage your saved memories on the Saved memories page."
    except ApiError as error:
        return error.message
    if analysis.language == "id":
        return (
            "Memori tersimpan sudah dihapus. Riwayat percakapan tetap disimpan."
            if action in ("clear", "forget")
            else "Memori tersimpan sudah diperbarui."
        )
    return (
        "Saved memory removed. Chat history is kept."
        if action in ("clear", "forget")
        else "Saved memory updated."
    )


async def memory_reply(state: ChatState) -> dict:
    text = state.get("memory_result") or "Manage saved memories on the Saved memories page."
    get_stream_writer()({"event": "token", "data": {"text": text}})
    return {"answer": text, "status": "completed", "sources": []}


def route(state: ChatState) -> str:
    analysis = state["analysis"]
    if not analysis.in_scope or analysis.unsafe:
        return "refuse"
    if analysis.intent == "memory":
        return "memory_reply"
    return "catalog" if analysis.intent == "catalog" else "retrieve"


def route_after_retrieve(state: ChatState) -> str:
    # A visual follow-up already holds its carried tables and goes straight to generation.
    if state["analysis"].follows_visual and state.get("current_visual"):
        return "generate"
    return "review_evidence"


def route_evidence(state: ChatState) -> str:
    return "refine_search" if state.get("retry_retrieval") else "generate"


def route_refinement(state: ChatState) -> str:
    return "retrieve" if state.get("retry_retrieval") else "generate"


async def refuse(state: ChatState) -> dict:
    analysis = state["analysis"]
    replies = GUARD_REFUSALS if analysis.unsafe else REFUSALS
    text = replies[analysis.language]
    get_stream_writer()({"event": "token", "data": {"text": text}})
    return {"answer": text, "status": "refused", "sources": [], "guarded": analysis.unsafe}


def _merge_selected_sources(found: list[dict], previous: dict | None) -> list[dict]:
    """Preserve passages already attached to an active visual without duplicating sheets."""
    if not previous or not previous.get("sources"):
        return found
    seen = {(s.get("document_id"), s.get("chunk_id"), (s.get("text") or "")[:80]) for s in found}
    seen_sheets = {
        (str(s.get("document_id")), s.get("worksheet")) for s in found if s.get("worksheet")
    }
    merged = list(found)
    for source in previous["sources"]:
        sheet_key = (str(source.get("document_id")), source.get("worksheet"))
        if source.get("worksheet") and sheet_key in seen_sheets:
            continue
        key = (source.get("document_id"), source.get("chunk_id"), (source.get("text") or "")[:80])
        if key not in seen:
            seen.add(key)
            if source.get("worksheet"):
                seen_sheets.add(sheet_key)
            merged.append(source)
    return merged


async def retrieve(state: ChatState) -> dict:
    write = get_stream_writer()
    write({"event": "status", "data": {"step": "searching", "space_ids": state["space_ids"]}})
    analysis = state["analysis"]
    attempt = state.get("retrieval_attempts", 0) + 1
    keywords = analysis.entity_keywords + analysis.theme_keywords
    carried = (state.get("current_visual") or {}).get("tables") or []
    found, (briefs, offered, table_error) = await asyncio.gather(
        search(analysis.question, keywords, state["space_ids"], state.get("document_ids")),
        discover(state, carried=carried),
    )
    sources = found or state.get("sources", [])
    if state.get("visualization_target"):
        sources = _merge_selected_sources(sources, state.get("visualization_context"))
    passage_tables = await asyncio.to_thread(extract_tables, sources)
    all_briefs = list(briefs) + [
        brief(alias, doc, card, include_labels=True)
        for alias, (doc, card, _) in passage_tables.items()
    ]
    return {
        "sources": sources,
        "available_tables": all_briefs,
        "table_candidates": offered,
        "passage_tables": passage_tables,
        "table_error": table_error,
        "retrieval_attempts": attempt,
    }


async def catalog(state: ChatState) -> dict:
    write = get_stream_writer()
    write({"event": "status", "data": {"step": "searching", "space_ids": state["space_ids"]}})
    analysis = state["analysis"]
    keywords = analysis.entity_keywords + analysis.theme_keywords
    scope = state.get("document_ids")
    sources = await catalog_sources(analysis.catalog_topic, keywords, state["space_ids"], scope)
    # A chat limited to some documents counts those alone, so the answer stays within them.
    counts = Counter(source["space_id"] for source in sources) if scope else await space_counts()
    return {"sources": sources, "counts": dict(counts)}


async def generate(state: ChatState) -> dict:
    analysis = state["analysis"]
    listing = analysis.intent == "catalog"
    effort = state.get("effort_override") or ("low" if listing else analysis.reasoning_effort)
    template = CATALOG_SYSTEM if listing else GENERATE_SYSTEM
    system = template.format(language=LANGUAGES[analysis.language])
    if any(source.get("worksheet") for source in state["sources"]) or state.get("available_tables"):
        system += (
            "\nNative spreadsheet excerpts show sample context and are not complete datasets. "
            "Query candidate tables for exact lookups, calculations, rankings and visuals."
        )
    if state.get("table_error"):
        system += (
            "\ntable_error states why the spreadsheet tables could not be queried; the "
            "calculations they would support remain unverified."
        )
    context = {
        "enabled_spaces": _space_names(state["space_ids"], state.get("space_names", {})),
        "numbered_sources": format_sources(state["sources"]),
        "active_document_counts": _counts(
            state.get("counts", {}), state["space_ids"], state.get("space_names", {})
        ),
        "available_tables": state.get("available_tables") or [],
        "table_error": state.get("table_error"),
        "room_summary": state.get("memory", ""),
        "history": state["history"],
        "saved_memories": [record["memory"] for record in saved_memories(state)],
    }
    return await respond(state, system, effort, get_stream_writer(), context)


def build_graph() -> CompiledStateGraph:
    builder = StateGraph(ChatState)
    builder.add_node(prepare)
    builder.add_node(analyze)
    builder.add_node(refuse)
    builder.add_node(retrieve)
    builder.add_node(review_evidence)
    builder.add_node(refine_search)
    builder.add_node(catalog)
    builder.add_node(generate)
    builder.add_node(memory_reply)
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "analyze")
    builder.add_conditional_edges(
        "analyze", route, ["retrieve", "catalog", "refuse", "memory_reply"]
    )
    builder.add_conditional_edges("retrieve", route_after_retrieve, ["review_evidence", "generate"])
    builder.add_conditional_edges(
        "review_evidence",
        route_evidence,
        ["refine_search", "generate"],
    )
    builder.add_conditional_edges(
        "refine_search",
        route_refinement,
        ["retrieve", "generate"],
    )
    builder.add_edge("catalog", "generate")
    builder.add_edge("generate", END)
    builder.add_edge("refuse", END)
    builder.add_edge("memory_reply", END)
    return builder.compile()


graph = build_graph()
