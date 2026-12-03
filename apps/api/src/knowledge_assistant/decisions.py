"""Typed System One decisions from TypeSafe's Jev, through LiteLLM's /v1/systemone route."""

import asyncio
import time
from typing import Annotated, Literal, Self, cast

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.runnables import chain
from pydantic import BaseModel, Field, model_validator

from knowledge_assistant import tracing
from knowledge_assistant.clients.llm import error_kind, gather_calls, http_client
from knowledge_assistant.metrics import LLM_CALL, LLM_ERRORS
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.pricing import cost_usd

# The LiteLLM aliases of the System One tasks, also their usage purposes.
TASKS = ("decide", "merge")
# Requests in flight when one question is judged for many items.
JUDGED_AT_ONCE = 32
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


class Usage(BaseModel):
    input_tokens: int = Field(ge=0, strict=True)
    output_tokens: int = Field(ge=0, strict=True)


class DecisionResult(BaseModel):
    model: str = Field(min_length=1)
    answers: dict[str, Annotated[NoulAnswer | ChoiceAnswer, Field(discriminator="type")]]
    usage: Usage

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


async def _request(payload: dict) -> dict:
    """A decision request, which LiteLLM retries and which falls back after 10 seconds."""
    response = await http_client(settings.llm_mode).post(
        f"{settings.litellm_url}/v1/systemone",
        json=payload,
        headers={"Authorization": f"Bearer {settings.litellm_api_key}"},
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


@chain
async def decide(payload: dict) -> DecisionResult:
    purpose = payload["model"]
    if purpose not in TASKS:
        raise ValueError("Unknown System One task")
    started = time.perf_counter()
    with tracing.decision_trace(payload) as span:
        try:
            raw = await _request(payload)
        except Exception as error:
            LLM_ERRORS.labels(purpose, error_kind(error)).inc()
            raise
        finally:
            LLM_CALL.labels(purpose).observe(time.perf_counter() - started)
        try:
            usage = Usage.model_validate(raw["usage"])
        except (KeyError, TypeError, ValueError):
            LLM_ERRORS.labels(purpose, "bad_response").inc()
            raise
        # Invalid answers still consume provider credits and must count toward spending totals.
        await adispatch_custom_event("system_one_usage", {"purpose": purpose, **usage.model_dump()})
        if span is not None:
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
            span.set_outputs(raw)
        try:
            result = DecisionResult.model_validate(raw)
            result.check_questions(payload["questions"])
        except ValueError:
            LLM_ERRORS.labels(purpose, "bad_response").inc()
            raise
        return result


async def chances(question: dict, states: list[dict]) -> list[float]:
    """The chance that a yes-or-no question holds for each state, each judged on its own."""
    semaphore = asyncio.Semaphore(JUDGED_AT_ONCE)

    async def judge(state: dict) -> float:
        async with semaphore:
            result = await decide.ainvoke(
                {"model": "decide", "state": state, "questions": {"holds": question}}
            )
        return cast(NoulAnswer, result.answers["holds"]).noul

    return await gather_calls(judge(state) for state in states)
