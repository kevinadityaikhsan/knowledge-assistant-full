"""An answer reaches its reader as written, and its trace records the numbers no evidence holds."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Self

import pytest
from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat import generation, grounding


@pytest.mark.parametrize(
    "text",
    [
        "The rate was 10.1% [12]. It fell.",
        "Steps:\n1. Report it online.\n2. Keep a record.",
        "It lasts more than 7 days.",
        "It fell by -0.4 points.",
        "It fell by 0.4 points.",
    ],
    ids=["citation", "list numbers", "number word", "negative", "fall without its sign"],
)
def test_markup_and_numbers_the_evidence_states_are_supported(text: str) -> None:
    evidence = grounding.allowed("Absence of 10.1%; over seven days; -0.4", {})
    assert grounding.unsupported(text, evidence) == []


def test_a_number_the_evidence_lacks_is_reported() -> None:
    text = "Special is 10.1% and primary 4.0%. The gap is 6.1 points."
    assert grounding.unsupported(text, {"10.1", "4.0"}) == ["6.1"]
    # A rise in the evidence supports no fall.
    assert grounding.unsupported("It moved by -0.4 points.", {"0.4"}) == ["-0.4"]


class Writer:
    """The answer model, writing one reply."""

    def __init__(self, reply: str) -> None:
        self.reply = reply

    def bind_tools(self, *_: object, **__: object) -> Self:
        return self

    def bind(self, **_: object) -> Self:
        return self

    async def astream(self, _: list) -> AsyncIterator[AIMessageChunk]:
        for word in self.reply.split(" "):
            yield AIMessageChunk(content=word + " ")


async def test_an_answer_shows_every_sentence_and_tags_its_trace_with_unsupported_numbers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reply = "Special schools miss 10.1% of sessions. The gap to primary is 6.1 points."
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: Writer(reply))
    tags: list[dict] = []
    monkeypatch.setattr(generation.tracing, "tag_trace", tags.append)
    analysis = SimpleNamespace(intent="knowledge", question="Rates", language="en")
    state = {"question": "Rates of 10.1%?", "analysis": analysis, "sources": []}
    events: list[dict] = []
    result = await generation.respond(state, "Answer.", "low", events.append)
    shown = "".join(e["data"]["text"] for e in events if e["event"] == "token")
    assert result["answer"] == shown and "6.1 points." in shown
    assert tags == [{"untraced_numbers": "6.1"}]
