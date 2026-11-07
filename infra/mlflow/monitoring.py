"""Online evaluation and issue detection for the answer traces, set on every start.

Judges score a sample of completed answers as their traces arrive; issue detection groups the
recurring problems among the answers once a day. Both run as MLflow server jobs, which call
models only through AI Gateway endpoints. Each endpoint here forwards to the LiteLLM alias of the
same name with the MLflow virtual key, so LiteLLM's key budget and spend log cover the calls.
"""

import json
import os

import mlflow
from mlflow.entities import GatewayEndpointModelConfig, GatewayModelLinkageType
from mlflow.genai.discovery.schedule import (
    DetectionCadence,
    DetectionSchedule,
    ScheduleModel,
    ScheduleTraceFilter,
)
from mlflow.genai.scorers import (
    RelevanceToQuery,
    RetrievalGroundedness,
    ScorerSamplingConfig,
    delete_scorer,
    list_scorers,
)
from mlflow.tracking import MlflowClient
from mlflow.tracking._tracking_service.utils import _get_store
from mlflow.utils.mlflow_tags import (
    MLFLOW_ISSUE_DETECTION_PRIORITIES,
    MLFLOW_ISSUE_DETECTION_SCHEDULE,
    MLFLOW_ISSUE_DETECTION_SCHEDULE_TRACE_FILTER,
)

EXPERIMENT = "knowledge-assistant"
LITELLM = "http://litellm:4000/v1"
# LiteLLM aliases: the evaluation judge, and a cheaper model for grouping issues.
JUDGE = "judge"
DETECTOR = "review"
SAMPLE_RATE = 0.25
ANSWERED = "trace.name = 'chat_answer' AND tags.status = 'completed'"
SCORERS = {
    "relevance_to_query": (RelevanceToQuery, ANSWERED),
    # Only knowledge answers search passages; catalog answers cite document cards.
    "retrieval_groundedness": (RetrievalGroundedness, f"{ANSWERED} AND tags.intent = 'knowledge'"),
}
PRIORITIES = (
    "Answers to employees' questions about company policies, from the cited passages of "
    "indexed documents. Look first for claims the passages don't support, wrong or missing "
    "citations, in-scope questions that were refused or left without an answer, and slow answers."
)


def ensure_endpoints() -> None:
    store = _get_store()
    value = {"api_key": os.environ["LITELLM_KEY_MLFLOW"]}
    address = {"api_base": LITELLM}
    secret = next(
        (s for s in store.list_secret_infos(provider="openai") if s.secret_name == "litellm"), None
    )
    if secret:
        store.update_gateway_secret(secret.secret_id, secret_value=value, auth_config=address)
    else:
        secret = store.create_gateway_secret("litellm", value, "openai", auth_config=address)
    definitions = {
        d.model_name: d for d in store.list_gateway_model_definitions(secret_id=secret.secret_id)
    }
    endpoints = {endpoint.name: endpoint for endpoint in store.list_gateway_endpoints()}
    for alias in (JUDGE, DETECTOR):
        if alias not in definitions:
            definitions[alias] = store.create_gateway_model_definition(
                name=alias, secret_id=secret.secret_id, provider="openai", model_name=alias
            )
        configs = [
            GatewayEndpointModelConfig(
                definitions[alias].model_definition_id, GatewayModelLinkageType.PRIMARY
            )
        ]
        # LiteLLM logs the spend, so the gateway keeps no usage traces of its own.
        if alias in endpoints:
            store.update_gateway_endpoint(
                endpoints[alias].endpoint_id, model_configs=configs, usage_tracking=False
            )
        else:
            store.create_gateway_endpoint(alias, configs, usage_tracking=False)
    print(f"Gateway endpoints {JUDGE} and {DETECTOR} forward to LiteLLM", flush=True)


def start_scorers(experiment_id: str) -> None:
    model = f"gateway:/{JUDGE}"
    registered = {scorer.name: scorer for scorer in list_scorers(experiment_id=experiment_id)}
    for name, (judge, filter_string) in SCORERS.items():
        sampling = ScorerSamplingConfig(sample_rate=SAMPLE_RATE, filter_string=filter_string)
        scorer = registered.get(name)
        if scorer and getattr(scorer, "model", None) == model:
            scorer.update(experiment_id=experiment_id, sampling_config=sampling)
        else:
            # A judge on another model is registered again, as a new judge.
            if scorer:
                delete_scorer(name=name, experiment_id=experiment_id, version="all")
            judge(model=model).register(name=name, experiment_id=experiment_id).start(
                experiment_id=experiment_id, sampling_config=sampling
            )
        print(f"Scoring {SAMPLE_RATE:.0%} of answers with {name}", flush=True)


def schedule_detection(experiment_id: str) -> None:
    schedule = DetectionSchedule(
        cadence=DetectionCadence.DAILY,
        timezone="Asia/Jakarta",
        model=ScheduleModel(endpoint_name=DETECTOR),
        # Only answer traces carry a status; indexing traces stay out.
        trace_filters=(ScheduleTraceFilter(field="tag", key="status", value="completed"),),
    )
    client = MlflowClient()
    client.set_experiment_tag(experiment_id, MLFLOW_ISSUE_DETECTION_SCHEDULE, schedule.to_json())
    client.set_experiment_tag(
        experiment_id,
        MLFLOW_ISSUE_DETECTION_SCHEDULE_TRACE_FILTER,
        schedule.trace_filters_to_json(),
    )
    client.set_experiment_tag(
        experiment_id,
        MLFLOW_ISSUE_DETECTION_PRIORITIES,
        json.dumps({"instructions": PRIORITIES}),
    )
    print(f"Issue detection runs daily at {schedule.fire_time} {schedule.timezone}", flush=True)


def main() -> None:
    ensure_endpoints()
    experiment = mlflow.set_experiment(EXPERIMENT)
    start_scorers(experiment.experiment_id)
    schedule_detection(experiment.experiment_id)


if __name__ == "__main__":
    main()
