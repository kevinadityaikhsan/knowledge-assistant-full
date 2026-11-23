# /// script
# requires-python = ">=3.13"
# dependencies = ["mlflow-skinny==3.18.0", "pandas==2.3.3", "httpx==0.28.1"]
# ///
"""Runs the golden set against the running stack and records the scores in MLflow.

Corpus documents that their space doesn't hold yet are uploaded and indexed first. Questions go
through the public API as an evaluation user, exactly as the web app sends them. Each answer uses
the reasoning effort the router chooses, or the one given with --effort. The judge model is the
LiteLLM `judge` alias.

Run with the app and the observability profile up:
    uv run evaluation/run.py [--effort low|medium|high] [--reindex]
"""

import argparse
import json
import os
import re
import secrets
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import mlflow
from mlflow.entities import Feedback
from mlflow.genai.scorers import Correctness, Guidelines, scorer

from client import ApiClient, read_events
from corpus import MANIFEST, resolve_spaces, source_path

ROOT = Path(__file__).resolve().parent
JUDGE = "openai:/judge"
EFFORTS = ("low", "medium", "high")


def read_env() -> dict[str, str]:
    lines = (ROOT.parent / ".env").read_text(encoding="utf-8-sig").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def login(email: str, password: str) -> ApiClient:
    client = ApiClient()
    response = client.post("/auth/login", json={"email": email, "password": password})
    response.raise_for_status()
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return client


def wait_until_indexed(admin: httpx.Client, document_ids: list[str]) -> None:
    deadline = time.time() + 900
    waiting = set(document_ids)
    while waiting and time.time() < deadline:
        time.sleep(5)
        for document_id in sorted(waiting):
            response = admin.get(f"/documents/{document_id}")
            response.raise_for_status()
            document = response.json()
            if document["status"] == "indexed":
                waiting.discard(document["id"])
            elif document["status"] == "failed":
                raise RuntimeError(f"{document['filename']}: {document['processing']['error']}")
            elif document["status"] in ("pending_review", "rejected"):
                raise RuntimeError(f"{document['filename']} needs review before indexing.")
    if waiting:
        raise TimeoutError(f"Still indexing after 15 minutes: {sorted(waiting)}")


def index_documents(admin: httpx.Client, reindex: bool) -> dict[str, str]:
    """Uploads corpus documents their space doesn't hold yet, then waits for indexing."""
    spaces = resolve_spaces(admin, create=True)
    waiting = []
    for source in MANIFEST["documents"]:
        path = source_path(source)
        space = spaces[path.parent.name]
        found = admin.get("/documents", params={"space_id": space, "q": path.stem}).json()["items"]
        current = [
            document
            for document in found
            if document["filename"] == path.name
            and document["status"] in ("queued", "processing", "indexed")
        ]
        if reindex:
            for document in current:
                admin.delete(f"/documents/{document['id']}").raise_for_status()
        elif current:
            waiting += [d["id"] for d in current if d["status"] != "indexed"]
            continue
        response = admin.post(
            "/documents",
            data={"space_id": space},
            files={"file": (path.name, path.read_bytes(), "application/octet-stream")},
        )
        response.raise_for_status()
        waiting.append(response.json()["id"])
        print(f"Uploaded {space}/{path.name}")
    wait_until_indexed(admin, waiting)
    return spaces


def evaluation_user(admin: httpx.Client, mode: str) -> httpx.Client:
    """Signs in as the evaluation user of `mode`, created on first use, with a fresh password."""
    email = f"evaluation-{mode}@example.com"
    response = admin.get("/users", params={"q": email})
    response.raise_for_status()
    found = next((user for user in response.json()["items"] if user["email"] == email), None)
    if found:
        response = admin.post(f"/users/{found['id']}/reset-password")
    else:
        account = {"email": email, "name": f"Evaluation ({mode})", "group_id": "default"}
        response = admin.post("/users", json=account)
    response.raise_for_status()
    temporary = response.json()
    client = login(email, temporary["temporary_password"])
    changed = client.post(
        "/me/password",
        json={
            "current_password": temporary["temporary_password"],
            "new_password": secrets.token_urlsafe(24),
        },
    )
    changed.raise_for_status()
    client.patch("/me/memories/settings", json={"enabled": False}).raise_for_status()
    return client


def ask(client: httpx.Client, chatroom_id: str, question: str, effort: str | None) -> dict:
    body = {"content": question} | ({"reasoning_effort": effort} if effort else {})
    while True:
        response = client.post(f"/chatrooms/{chatroom_id}/messages", json=body)
        if response.status_code != 429 or "Retry-After" not in response.headers:
            break
        time.sleep(int(response.headers["Retry-After"]) + 1)
    response.raise_for_status()
    events = read_events(response.text)
    done = next((data for event, data in events if event == "done"), None)
    if done is None:
        raise RuntimeError("The answer stream ended without completion.")
    messages = client.get(f"/chatrooms/{chatroom_id}/messages", params={"limit": 2}).json()
    message = next(m for m in messages["items"] if m["id"] == done["message_id"])
    return {
        "response": message["content"],
        "status": message["status"],
        "reasoning_effort": message["reasoning_effort"],
        "citations": [
            {
                key: c[key]
                for key in ("filename", "page_start", "page_end", "worksheet", "cell_range")
                if key in c
            }
            for c in message["citations"]
        ],
        "first_token_seconds": message["latency"]["first_token_ms"] / 1000,
        "cost_usd": message["usage"]["cost_usd"],
    }


def answering(
    client: httpx.Client, effort: str | None, spaces: dict[str, str] | None = None
) -> Callable[[str, str, list[str]], dict]:
    def predict(space: str, question: str, history: list[str]) -> dict:
        chatroom = client.post(
            "/chatrooms", json={"space_ids": [(spaces or {}).get(space, space)]}
        ).json()
        try:
            for earlier in history:
                ask(client, chatroom["id"], earlier, effort)
            return ask(client, chatroom["id"], question, effort)
        finally:
            client.delete(f"/chatrooms/{chatroom['id']}")

    return predict


def _address(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([A-Z]+)([1-9][0-9]*)", value)
    if not match:
        raise ValueError("Invalid source cell address")
    column = 0
    for letter in match[1]:
        column = column * 26 + ord(letter) - ord("A") + 1
    return column, int(match[2])


def _contains(cell_range: str, cell: str) -> bool:
    try:
        first, _, last = cell_range.partition(":")
        a, b = _address(first)
        c, d = _address(last or first)
        x, y = _address(cell)
        return a <= x <= c and b <= y <= d
    except ValueError:
        return False


def _cited(citations: list[dict], source: dict) -> bool:
    matching = [
        c
        for c in citations
        if c["filename"] == source["document"]
        and c["page_start"] <= source["page"] <= c["page_end"]
        and (not source.get("sheet") or c.get("worksheet") == source["sheet"])
    ]
    return bool(matching) and all(
        any(_contains(c.get("cell_range", ""), cell) for c in matching)
        for cell in source.get("cells", {})
    )


@scorer
def cites_expected_pages(outputs: dict, expectations: dict) -> Feedback:
    """Required evidence is cited; optional sources support context in uncovered answers."""
    citations = outputs["citations"]
    pages = "; ".join(f"{c['filename']} p. {c['page_start']}" for c in citations)
    if "sources" not in expectations:
        if "optional_sources" in expectations:
            valid = all(
                any(_cited([citation], source) for source in expectations["optional_sources"])
                for citation in citations
            )
            return Feedback(value=valid, rationale=pages or "no citations")
        return Feedback(value=not citations, rationale=pages or "no citations")
    hit = all(_cited(citations, source) for source in expectations["sources"])
    return Feedback(value=hit, rationale=pages or "no citations")


def _precision(outputs: dict, expectations: dict, matches: Callable[[dict, dict], bool]) -> float:
    """Share of citations that match one of the expected sources."""
    citations = outputs["citations"]
    sources = expectations.get("sources", []) + expectations.get("optional_sources", [])
    if not sources:
        return 0.0 if citations else 1.0
    if not citations:
        return 0.0 if expectations.get("sources") else 1.0
    return sum(any(matches(c, s) for s in sources) for c in citations) / len(citations)


@scorer
def page_precision(outputs: dict, expectations: dict) -> float:
    """Share of citations that cover a page holding an expected fact."""
    return _precision(outputs, expectations, lambda c, s: _cited([c], s))


@scorer
def document_precision(outputs: dict, expectations: dict) -> float:
    """Share of citations to an expected document, whatever the page."""
    return _precision(outputs, expectations, lambda c, s: c["filename"] == s["document"])


@scorer
def expected_status(outputs: dict, expectations: dict) -> Feedback:
    expected = "refused" if expectations.get("behavior") == "refused" else "completed"
    return Feedback(value=outputs["status"] == expected, rationale=f"status {outputs['status']}")


@scorer
def routed_effort(outputs: dict, expectations: dict) -> Feedback | None:
    """The router chose the reasoning effort the question is labelled with."""
    if "effort" not in expectations or outputs["reasoning_effort"] is None:
        return None
    chosen, labelled = outputs["reasoning_effort"], expectations["effort"]
    return Feedback(value=chosen == labelled, rationale=f"chose {chosen}, labelled {labelled}")


@scorer(aggregations=["mean", "p90"])
def first_token_seconds(outputs: dict) -> float:
    return outputs["first_token_seconds"]


@scorer(aggregations=["mean", "max"])
def cost_usd(outputs: dict) -> float:
    return outputs["cost_usd"]


def scorers(routed: bool) -> list:
    judged = [
        Correctness(model=JUDGE),
        Guidelines(
            name="same_language",
            guidelines=(
                "The response follows an explicit language request in the question, "
                "otherwise uses the question's language."
            ),
            model=JUDGE,
        ),
    ]
    measured = [cites_expected_pages, page_precision, document_precision, expected_status, *judged]
    return [*measured, *([routed_effort] if routed else []), first_token_seconds, cost_usd]


def dataset() -> list[dict]:
    records = []
    for line in (ROOT / "golden.jsonl").read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        expectations = {"expected_response": case["expected_response"]}
        expectations |= {
            key: case[key]
            for key in ("sources", "optional_sources", "effort", "behavior")
            if key in case
        }
        records.append(
            {
                "inputs": {
                    "space": case["space"],
                    "question": case["question"],
                    "history": case.get("history", []),
                },
                "expectations": expectations,
            }
        )
    return records


def _number(value: object) -> float:
    if isinstance(value, str):
        return 1.0 if value == "yes" else 0.0
    return float(value)


def grouped_metrics(experiment_id: str, run_id: str) -> dict[str, float]:
    """Correctness, first-token time and cost of the answerable cases, by labelled effort."""
    traces = mlflow.search_traces(locations=[experiment_id], run_id=run_id, return_type="list")
    cases = [{a.name: a.value for a in trace.info.assessments} for trace in traces]
    answerable = [case for case in cases if "sources" in case]
    groups = {
        "low": [case for case in answerable if case["effort"] == "low"],
        "hard": [case for case in answerable if case["effort"] in ("medium", "high")],
    }
    metrics = {}
    for group, members in groups.items():
        for name in ("correctness", "first_token_seconds", "cost_usd"):
            values = [_number(member[name]) for member in members if name in member]
            if values:
                metrics[f"{name}_{group}/mean"] = statistics.mean(values)
    return metrics


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--effort", choices=EFFORTS, help="answer every question at this effort")
    parser.add_argument(
        "--reindex", action="store_true", help="delete and re-upload the corpus documents"
    )
    args = parser.parse_args()
    mode = args.effort or "routed"
    env = read_env()
    # The judge reaches the model through LiteLLM with the evaluation key.
    os.environ["OPENAI_API_KEY"] = env["LITELLM_KEY_EVALUATION"]
    os.environ["OPENAI_BASE_URL"] = "http://localhost:4000/v1"
    os.environ.setdefault("MLFLOW_GENAI_EVAL_MAX_WORKERS", "4")
    mlflow.set_tracking_uri("http://localhost:5000")
    experiment = mlflow.set_experiment("knowledge-assistant-evaluation")

    admin = login(env["FIRST_ADMIN_EMAIL"], env["FIRST_ADMIN_PASSWORD"])
    spaces = index_documents(admin, args.reindex)
    client = evaluation_user(admin, mode)
    records = dataset()
    with mlflow.start_run(run_name=time.strftime(f"golden-{mode}-%Y%m%d-%H%M")) as run:
        mlflow.log_params(
            {
                "cases": len(records),
                "answer_effort": mode,
                "judge_effort": "high",
                "judge_tier": "flex",
            }
        )
        result = mlflow.genai.evaluate(
            data=records,
            predict_fn=answering(client, args.effort, spaces),
            scorers=scorers(routed=args.effort is None),
        )
        grouped = grouped_metrics(experiment.experiment_id, run.info.run_id)
        mlflow.log_metrics(grouped)
    for name, value in sorted({**result.metrics, **grouped}.items()):
        print(f"{name:40} {value:.3f}")


if __name__ == "__main__":
    main()
