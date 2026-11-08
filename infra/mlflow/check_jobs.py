"""Check monitoring jobs on an isolated MLflow server with an empty SQLite test database.

Run inside the pinned MLflow image, with the executor server already using the same database.
Set MLFLOW_JOB_CHECK_STORE_URI to a sqlite:////tmp/ URI; no production store is accepted.
Each test experiment has no traces or scorers, so these jobs never invoke a model.
"""

import os
import time
from collections.abc import Callable
from typing import Any

import mlflow

# Loading the registry first avoids circular imports in individual job modules.
import mlflow.server.jobs.utils as job_utils
from mlflow.genai.discovery.job import run_scheduled_issue_detection_job
from mlflow.genai.scorers.job import run_online_trace_scorer_job
from mlflow.server.constants import BACKEND_STORE_URI_ENV_VAR
from mlflow.server.jobs import get_job, submit_job


def wait_for_job(function: Callable[..., Any], params: dict[str, Any], expected: str) -> Any:
    job = submit_job(function, params)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        current = get_job(job.job_id)
        if str(current.status) in {"SUCCEEDED", "FAILED", "CANCELED"}:
            assert str(current.status) == expected, (function.__name__, current.status)
            print(f"{function.__name__}: {current.status}", flush=True)
            return current.result
        time.sleep(0.5)
    raise AssertionError(f"{function.__name__} did not finish")


def main() -> None:
    uri = os.environ.get("MLFLOW_JOB_CHECK_STORE_URI", "")
    if not uri.startswith("sqlite:////tmp/"):
        raise ValueError("Use an isolated SQLite test database under /tmp")
    assert job_utils.get_job_execution_engine() == "executor"
    os.environ[BACKEND_STORE_URI_ENV_VAR] = uri
    mlflow.set_tracking_uri(uri)
    client = mlflow.MlflowClient()
    experiment_id = client.create_experiment(f"executor-check-{time.time_ns()}")
    scoring = {"experiment_id": experiment_id, "online_scorers": []}
    wait_for_job(run_online_trace_scorer_job, scoring, "SUCCEEDED")
    wait_for_job(
        run_scheduled_issue_detection_job,
        {
            "experiment_id": experiment_id,
            "window_lower_bound_ms": 0,
            "window_upper_bound_ms": int(time.time() * 1000),
            "categories": [],
        },
        "SUCCEEDED",
    )
    wait_for_job(
        run_scheduled_issue_detection_job,
        {
            "experiment_id": "missing-experiment",
            "window_lower_bound_ms": 0,
            "window_upper_bound_ms": int(time.time() * 1000),
            "categories": [],
        },
        "FAILED",
    )
    wait_for_job(run_online_trace_scorer_job, scoring, "SUCCEEDED")
    print("Monitoring job dispatch survives a failed job; no model calls were made.")


if __name__ == "__main__":
    main()
