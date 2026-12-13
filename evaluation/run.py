# /// script
# requires-python = ">=3.13"
# dependencies = ["mlflow-skinny==3.18.0", "pandas==2.3.3", "httpx==0.28.1"]
# ///
"""Runs the golden set through the public API and records the scores in MLflow."""

import argparse
import json
import os
import re
import secrets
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
    """Waits for the corpus documents in the app, or deletes and uploads them all to reindex."""
    spaces = resolve_spaces(admin, create=reindex)
    waiting, missing = [], []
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
        if not reindex:
            waiting += [d["id"] for d in current if d["status"] != "indexed"]
            if not current:
                missing.append(f"{path.parent.name}/{path.name}")
            continue
        for document in current:
            admin.delete(f"/documents/{document['id']}").raise_for_status()
        response = admin.post(
            "/documents",
            data={"space_id": space},
            files={"file": (path.name, path.read_bytes(), "application/octet-stream")},
        )
        response.raise_for_status()
        waiting.append(response.json()["id"])
        print(f"Uploaded {space}/{path.name}")
    for name in missing:
        print(f"Not in the app, so cases citing it can fail: {name}")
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
    @mlflow.trace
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
    """Whether the required evidence is cited, with optional sources allowed as context."""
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
def answer_effort(outputs: dict) -> Feedback | None:
    """The reasoning effort the answer was written at, Jev's choice unless the run fixes one."""
    if outputs["reasoning_effort"] is None:
        return None
    return Feedback(value=outputs["reasoning_effort"])


@scorer(aggregations=["mean", "p90"])
def first_token_seconds(outputs: dict) -> float:
    return outputs["first_token_seconds"]


@scorer(aggregations=["mean", "max"])
def cost_usd(outputs: dict) -> float:
    return outputs["cost_usd"]


def scorers() -> list:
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
    return [*measured, answer_effort, first_token_seconds, cost_usd]


def dataset(chosen: list[str] | None) -> list[dict]:
    """The golden cases, or those named in `chosen`, with the case id among the expectations."""
    cases = [
        json.loads(line)
        for line in (ROOT / "golden.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    if chosen:
        unknown = set(chosen) - {case["id"] for case in cases}
        if unknown:
            raise SystemExit(f"Unknown cases: {sorted(unknown)}")
        cases = [case for case in cases if case["id"] in chosen]
    records = []
    for case in cases:
        expectations = {"case": case["id"], "expected_response": case["expected_response"]}
        expectations |= {
            key: case[key] for key in ("sources", "optional_sources", "behavior") if key in case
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


def case_results(experiment_id: str, run_id: str) -> list[dict]:
    """Each case's scores in the run, so two runs of the same cases compare case by case."""
    traces = mlflow.search_traces(locations=[experiment_id], run_id=run_id, return_type="list")
    names = ("case", "answer_effort", "correctness", "cites_expected_pages", "expected_status")
    names += ("same_language", "first_token_seconds", "cost_usd")
    found = [{a.name: a.value for a in trace.info.assessments} for trace in traces]
    return sorted(({name: case.get(name) for name in names} for case in found), key=str)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--effort", choices=EFFORTS, help="answer every question at this effort")
    parser.add_argument(
        "--reindex", action="store_true", help="delete and upload again every corpus document"
    )
    parser.add_argument("--case", action="append", help="run only this case id, repeatable")
    args = parser.parse_args()
    mode = args.effort or "routed"
    env = read_env()
    # The judge reaches the model through LiteLLM with the evaluation key.
    os.environ["OPENAI_API_KEY"] = env["LITELLM_KEY_EVALUATION"]
    os.environ["OPENAI_BASE_URL"] = "http://localhost:4000/v1"
    os.environ.setdefault("MLFLOW_GENAI_EVAL_MAX_WORKERS", "4")
    # Each answer traces itself, so MLflow need not ask the first case once more to check.
    os.environ["MLFLOW_GENAI_EVAL_SKIP_TRACE_VALIDATION"] = "true"
    mlflow.set_tracking_uri("http://localhost:5000")
    experiment = mlflow.set_experiment("knowledge-assistant-evaluation")

    admin = login(env["FIRST_ADMIN_EMAIL"], env["FIRST_ADMIN_PASSWORD"])
    spaces = index_documents(admin, args.reindex)
    client = evaluation_user(admin, mode)
    records = dataset(args.case)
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
            scorers=scorers(),
        )
        cases = case_results(experiment.experiment_id, run.info.run_id)
        mlflow.log_dict(cases, "cases.json")
    for name, value in sorted(result.metrics.items()):
        print(f"{name:40} {value:.3f}")
    print(json.dumps(cases, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
