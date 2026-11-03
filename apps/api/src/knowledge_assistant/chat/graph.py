"""Chat graph: analyze the question, then refuse it, or gather sources and generate a cited answer.

Sources are passages for questions about what the documents say, and the document catalog for
questions about which documents exist. The analysis reads the conversation memory and sets the
reasoning effort of the answer; a request can set the effort instead. Nodes report progress as
custom stream events {"event": ..., "data": ...} and return state; the caller saves the result.
"""

from collections import Counter
from typing import Literal, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, Field

from knowledge_assistant.chat.prompts import (
    ANALYZE_SYSTEM,
    CATALOG_SYSTEM,
    GENERATE_SYSTEM,
    LANGUAGES,
    MEMORY,
    REFUSALS,
    SCOPE,
    format_sources,
)
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.retrieval.catalog import catalog_sources, space_counts
from knowledge_assistant.retrieval.search import search
from knowledge_assistant.spaces.catalog import SPACES

Effort = Literal["low", "medium", "high"]


class Analysis(BaseModel):
    in_scope: bool = Field(
        description="True for a work question the knowledge spaces could answer."
    )
    language: Literal["id", "en"] = Field(
        description="'id' when the user writes in Indonesian, otherwise 'en'."
    )
    intent: Literal["knowledge", "catalog"] = Field(
        description=(
            "catalog: which documents exist, how many, or whether one covers a topic, e.g. "
            "'Is there a document about petty cash?'. knowledge: what the documents say."
        )
    )
    catalog_topic: str = Field(
        description="For catalog: the topic asked about; empty when asking about every document."
    )
    question: str = Field(description="The latest user message rewritten as a standalone question.")
    entity_keywords: list[str] = Field(
        description="Up to 5 specific names, terms, forms or systems in the question."
    )
    theme_keywords: list[str] = Field(description="Up to 3 broader topics of the question.")
    reasoning_effort: Effort = Field(
        description=(
            "Reasoning the answer needs. "
            "low: one fact or definition, e.g. 'What is the deadline for this form?'. "
            "medium: one rule applied to the user's case, one calculation or one comparison, "
            "e.g. 'Does a purchase of this amount need approval?' or 'How much do I get for "
            "four days?'. "
            "high: two or more rules or documents combined, where one result feeds the next or a "
            "condition decides the outcome, e.g. 'Which of my costs are covered, and who must "
            "approve the total?'."
        )
    )


class ChatState(TypedDict, total=False):
    question: str
    memory: str
    history: list[tuple[str, str]]
    space_ids: list[str]
    document_ids: list[str] | None
    document_names: list[str] | None
    effort_override: Effort | None
    analysis: Analysis
    sources: list[dict]
    counts: dict[str, int]
    reasoning_effort: Effort
    answer: str
    status: str


def _space_names(space_ids: list[str]) -> str:
    return ", ".join(SPACES[space_id]["name"] for space_id in space_ids)


def _counts(counts: dict[str, int], space_ids: list[str]) -> str:
    return "; ".join(
        f"{SPACES[space_id]['name']} {n}"
        + ("" if space_id in space_ids else " (not searched in this chat)")
        for space_id, n in counts.items()
    )


async def analyze(state: ChatState) -> dict:
    get_stream_writer()({"event": "status", "data": {"step": "analyzing"}})
    model = chat_model("analyze").with_structured_output(Analysis, method="json_schema")
    memory = MEMORY.format(summary=state["memory"]) if state.get("memory") else ""
    names = state.get("document_names")
    scope = SCOPE.format(documents=", ".join(names)) if names else ""
    system = ANALYZE_SYSTEM.format(
        spaces=_space_names(state["space_ids"]), scope=scope, memory=memory
    )
    prompt = [
        ("system", system),
        *state["history"],
        ("human", state["question"]),
    ]
    analysis: Analysis = await model.ainvoke(prompt)
    if not analysis.question.strip():
        analysis = analysis.model_copy(update={"question": state["question"]})
    return {"analysis": analysis}


def route(state: ChatState) -> str:
    analysis = state["analysis"]
    if not analysis.in_scope:
        return "refuse"
    return "catalog" if analysis.intent == "catalog" else "retrieve"


async def refuse(state: ChatState) -> dict:
    text = REFUSALS[state["analysis"].language]
    get_stream_writer()({"event": "token", "data": {"text": text}})
    return {"answer": text, "status": "refused", "sources": []}


async def retrieve(state: ChatState) -> dict:
    write = get_stream_writer()
    write({"event": "status", "data": {"step": "searching", "space_ids": state["space_ids"]}})
    analysis = state["analysis"]
    keywords = analysis.entity_keywords + analysis.theme_keywords
    sources = await search(
        analysis.question, keywords, state["space_ids"], state.get("document_ids")
    )
    return {"sources": sources}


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
    get_stream_writer()({"event": "status", "data": {"step": "writing", "effort": effort}})
    template = CATALOG_SYSTEM if listing else GENERATE_SYSTEM
    system = template.format(
        spaces=_space_names(state["space_ids"]),
        language=LANGUAGES[analysis.language],
        sources=format_sources(state["sources"]),
        counts=_counts(state.get("counts", {}), state["space_ids"]),
    )
    model = chat_model("chat", streaming=True, reasoning_effort=effort)
    message = await model.ainvoke([("system", system), ("human", analysis.question)])
    return {"answer": message.text, "status": "completed", "reasoning_effort": effort}


def build_graph() -> CompiledStateGraph:
    builder = StateGraph(ChatState)
    builder.add_node(analyze)
    builder.add_node(refuse)
    builder.add_node(retrieve)
    builder.add_node(catalog)
    builder.add_node(generate)
    builder.add_edge(START, "analyze")
    builder.add_conditional_edges("analyze", route, ["retrieve", "catalog", "refuse"])
    builder.add_edge("retrieve", "generate")
    builder.add_edge("catalog", "generate")
    builder.add_edge("generate", END)
    builder.add_edge("refuse", END)
    return builder.compile()


graph = build_graph()
