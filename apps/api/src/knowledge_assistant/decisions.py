"""Typed System One decisions from TypeSafe's Jev, through LiteLLM's /v1/systemone route."""

import json
import logging
import time
from collections.abc import Iterator
from functools import partial
from typing import Annotated, Literal, NamedTuple, Self, cast

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.runnables import chain
from pydantic import BaseModel, Field, model_validator

from knowledge_assistant import tracing
from knowledge_assistant.aliases import ALIASES
from knowledge_assistant.clients.llm import (
    Refused,
    ask_checked,
    error_kind,
    gather_calls,
    http_client,
    request_key,
)
from knowledge_assistant.clients.redis import redis
from knowledge_assistant.lineage import answered, current, reused
from knowledge_assistant.metrics import LLM_CALL, LLM_ERRORS
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.pricing import cost_usd
from knowledge_assistant.usage.tracker import UsageTracker

# The LiteLLM aliases of the System One tasks, also their usage purposes.
TASKS = ("decide", "decide_indexing")
# Items one request judges, each by a question of its own, within the model's context.
JUDGED_TOGETHER = 4
JUDGED_CHARS = 30_000
CALL_SECONDS = 5
SAVED_SECONDS = 24 * 60 * 60

logger = logging.getLogger(__name__)

Probability = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False, strict=True)]


class NoulAnswer(BaseModel):
    type: Literal["noul"]
    noul: Probability


class ChoiceAnswer(BaseModel):
    type: Literal["choice"]
    choice: str
    probabilities: dict[str, Probability] = Field(min_length=2)
    confidence: Probability

    @model_validator(mode="after")
    def valid_distribution(self) -> Self:
        if self.choice not in self.probabilities:
            raise ValueError("Selected choice is absent from the distribution")
        # Reported probabilities can be rounded to two decimal places.
        tolerance = 0.005 * len(self.probabilities) + 1e-9
        if abs(sum(self.probabilities.values()) - 1) > tolerance:
            raise ValueError("Choice probabilities must sum to one")
        if self.probabilities[self.choice] < max(self.probabilities.values()):
            raise ValueError("Selected choice must have the highest probability")
        # Confidence normalizes the top probability, and both reported values may be rounded.
        count = len(self.probabilities)
        expected_confidence = (self.probabilities[self.choice] - 1 / count) / (1 - 1 / count)
        rounding = 0.005 / (1 - 1 / count) + 0.005 + 1e-9
        if abs(self.confidence - expected_confidence) > rounding:
            raise ValueError("Choice confidence does not match its probabilities")
        return self


class ScoreAnswer(BaseModel):
    """A position on an ordered scale whose levels are numbered from 0, lowest first."""

    type: Literal["score"]
    score: float = Field(ge=0, allow_inf_nan=False, strict=True)
    probabilities: dict[str, Probability] = Field(min_length=2)
    confidence: Probability

    @model_validator(mode="after")
    def valid_distribution(self) -> Self:
        if set(self.probabilities) != {str(level) for level in range(len(self.probabilities))}:
            raise ValueError("Score levels must be numbered from 0")
        tolerance = 0.005 * len(self.probabilities) + 1e-9
        if abs(sum(self.probabilities.values()) - 1) > tolerance:
            raise ValueError("Score probabilities must sum to one")
        # The score is the probability-weighted mean level, and the probabilities may be rounded.
        mean = sum(int(level) * chance for level, chance in self.probabilities.items())
        if abs(self.score - mean) > tolerance * len(self.probabilities):
            raise ValueError("Score does not match its probabilities")
        return self

    @property
    def level(self) -> int:
        """The nearest level, a score midway between two taking the higher."""
        return int(self.score + 0.5)


class Usage(BaseModel):
    input_tokens: int = Field(ge=0, strict=True)
    output_tokens: int = Field(ge=0, strict=True)


class DecisionResult(BaseModel):
    model: str = Field(min_length=1)
    answers: dict[
        str, Annotated[NoulAnswer | ChoiceAnswer | ScoreAnswer, Field(discriminator="type")]
    ]
    usage: Usage
    # The id of the kept answer, by which a decision names what it rests on, inside a run alone.
    answer: str = ""

    def check_questions(self, questions: dict) -> None:
        if self.answers.keys() != questions.keys():
            raise ValueError("System One answer names do not match the questions")
        for name, question in questions.items():
            answer = self.answers[name]
            if answer.type != question["type"]:
                raise ValueError("System One answer type does not match the question")
            if (
                isinstance(answer, ChoiceAnswer)
                and answer.probabilities.keys() != question["criteria"].keys()
            ):
                raise ValueError("System One choice options do not match the question")
            if isinstance(answer, ScoreAnswer) and len(answer.probabilities) != len(
                question["criteria"]
            ):
                raise ValueError("System One score levels do not match the question")


async def _request(payload: dict) -> dict:
    response = await http_client(settings.llm_mode).post(
        f"{settings.litellm_url}/v1/systemone",
        json=payload,
        headers={"Authorization": f"Bearer {settings.litellm_api_key}"},
        timeout=CALL_SECONDS,
    )
    response.raise_for_status()
    return response.json()


async def _ask(payload: dict, tries: list[dict] | None = None) -> DecisionResult:
    """One call's checked answers, with its usage counted and traced, and each answer noted."""
    purpose = payload["model"]
    started = time.perf_counter()
    with tracing.decision_trace(payload) as span:
        try:
            raw = await _request(payload)
            # The answer as received, kept beside any its checks refuse before it.
            if tries is not None:
                tries.append({"model": raw.get("model"), "answers": raw.get("answers")})
        except Exception as error:
            LLM_ERRORS.labels(purpose, error_kind(error)).inc()
            raise
        finally:
            LLM_CALL.labels(purpose).observe(time.perf_counter() - started)
        try:
            usage = Usage.model_validate(raw["usage"])
        except (KeyError, TypeError, ValueError) as error:
            raise Refused("The decision model's answer states no usage.", repr(error)) from error
        # Invalid answers still consume provider credits and must count toward spending totals.
        await adispatch_custom_event("system_one_usage", {"purpose": purpose, **usage.model_dump()})
        if span is not None:
            span.set_outputs(raw.get("answers"))
            cost = cost_usd(purpose, usage.input_tokens, usage.output_tokens)
            span.set_attributes(
                {
                    "mlflow.chat.tokenUsage": {
                        **usage.model_dump(),
                        "total_tokens": usage.input_tokens + usage.output_tokens,
                    },
                    "mlflow.llm.model": raw.get("model"),
                    "mlflow.llm.cost": {
                        "input_cost": cost,
                        "output_cost": 0.0,
                        "total_cost": cost,
                    },
                }
            )
        try:
            result = DecisionResult.model_validate(raw)
            result.check_questions(payload["questions"])
        except ValueError as error:
            reason = "The decision model's answers don't match the questions asked."
            raise Refused(reason, str(error)) from error
        return result


async def _checked(payload: dict, tries: list[dict] | None = None) -> DecisionResult:
    """The answers as their checks accept them, each refusal kept in the asking step's record."""
    refusals: list[str] = []
    try:
        return await ask_checked(payload["model"], lambda _: _ask(payload, tries), refusals)
    finally:
        if refusals:
            await adispatch_custom_event("model_refusals", refusals)


async def _cached(payload: dict, request: str) -> DecisionResult:
    """The answers outside a run, which keeps no answer, with the same request asked once a day."""
    if settings.llm_mode != "live":
        return await _checked(payload)
    key = "jev-answers:" + request
    if saved := await redis.get(key):
        return DecisionResult.model_validate_json(saved)
    result = await _checked(payload)
    await redis.set(key, result.model_dump_json(), ex=SAVED_SECONDS)
    return result


def _held(payload: dict, answer: dict) -> DecisionResult:
    """A kept answer as a result, which spends nothing when read again."""
    result = DecisionResult.model_validate(
        {**answer, "usage": Usage(input_tokens=0, output_tokens=0)}
    )
    result.check_questions(payload["questions"])
    return result


@chain
async def decide(payload: dict) -> DecisionResult:
    """Answers to typed questions, kept as received where a run's items rest on them."""
    if payload["model"] not in TASKS:
        raise ValueError("Unknown System One task")
    request = request_key(payload["model"], json.dumps(payload))
    if current() is None:
        return await _cached(payload, request)
    if found := await reused(request, partial(_held, payload)):
        result, answer = found
    else:
        tries: list[dict] = []
        result = await _checked(payload, tries)
        task = payload["model"]
        answer = await answered(request, task, ALIASES[task].model, payload, tries)
    return result.model_copy(update={"answer": answer})


class Judgment(NamedTuple):
    """A model's chance for one item, with the kept answer and the question it reads."""

    value: float
    answer: str
    question: str


def _together(items: list[dict], count: int) -> Iterator[list[dict]]:
    """The items in order, up to `count` and JUDGED_CHARS to a group."""
    group: list[dict] = []
    for item in items:
        size = len(str([*group, item]))
        if group and (len(group) == count or size > JUDGED_CHARS):
            yield group
            group = []
        group.append(item)
    if group:
        yield group


async def chances(
    question: dict,
    name: str,
    items: list[dict],
    /,
    *,
    task: str = "decide",
    together: int = JUDGED_TOGETHER,
    tracker: UsageTracker | None = None,
    **context: str | dict,
) -> list[Judgment]:
    """The chance that a yes-or-no question about `name` holds for each item, with its answer."""
    # Inside a chat the calls count in its own run, while indexing passes its stage's tracker.
    asked = decide.with_config(callbacks=tracing.callbacks(tracker)) if tracker else decide

    async def judge(group: list[dict]) -> list[Judgment]:
        named = {f"{name}_{n}": item for n, item in enumerate(group, 1)}
        text = question["instructions"]
        questions = {
            key: {**question, "instructions": text.replace(f"`{name}", f"`{key}")} for key in named
        }
        result = await asked.ainvoke(
            {"model": task, "state": {**context, **named}, "questions": questions}
        )
        return [
            Judgment(cast(NoulAnswer, result.answers[key]).noul, result.answer, key)
            for key in named
        ]

    judged = await gather_calls(judge(group) for group in _together(items, together))
    return [chance for group in judged for chance in group]
