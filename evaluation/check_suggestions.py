"""Paid check that suggested questions are answered in full in both languages, run with `--live`."""

import argparse
import asyncio
import json
import os
import secrets
import time
from collections import defaultdict

from bson import ObjectId

from client import ApiClient, read_events
from knowledge_assistant.clients.mongo import documents, messages

API = os.environ.get("EVALUATION_API", "http://api:8000/api/v1")
EMAIL = "evaluation-suggestions@example.com"
# The shares a run must reach: answered in full, citing the question's own document, pairs alike.
FULL = 0.85
CITED = 0.95
ALIKE = 0.90
# A tapped English question after an Indonesian answer, which shows the answer language it gets.
EARLIER = "Apa isi dokumen ini secara singkat?"


def login(email: str, password: str) -> ApiClient:
    client = ApiClient(API)
    response = client.post("/auth/login", json={"email": email, "password": password})
    response.raise_for_status()
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return client


def account(admin: ApiClient, active: bool) -> str:
    """The evaluation account's id, created on first use, switched on or off."""
    found = admin.get("/users", params={"q": EMAIL}).json()["items"]
    user = next((item for item in found if item["email"] == EMAIL), None)
    if user is None:
        body = {"email": EMAIL, "name": "Evaluation (suggestions)", "group_id": "default"}
        user = admin.post("/users", json=body).json()["user"]
    admin.patch(f"/users/{user['id']}", json={"is_active": active, "daily_cost_limit_usd": 2})
    return user["id"]


def evaluation_user(admin: ApiClient) -> ApiClient:
    user_id = account(admin, True)
    temporary = admin.post(f"/users/{user_id}/reset-password").json()["temporary_password"]
    password = secrets.token_urlsafe(24)
    login(EMAIL, temporary).post(
        "/me/password", json={"current_password": temporary, "new_password": password}
    ).raise_for_status()
    # A changed password ends the session it was changed in.
    client = login(EMAIL, password)
    client.patch("/me/memories/settings", json={"enabled": False}).raise_for_status()
    return client


def ask(client: ApiClient, room: str, question: str) -> str:
    while True:
        response = client.post(f"/chatrooms/{room}/messages", json={"content": question})
        if response.status_code != 429 or "Retry-After" not in response.headers:
            break
        time.sleep(int(response.headers["Retry-After"]) + 1)
    response.raise_for_status()
    return next(data for event, data in read_events(response.text) if event == "done")["message_id"]


async def judged(message_id: str) -> dict:
    """The saved answer once its coverage is judged, which runs after it is saved."""
    for _ in range(90):
        message = await messages.find_one({"_id": ObjectId(message_id)})
        if message.get("coverage"):
            return message
        await asyncio.sleep(2)
    return message


async def check(client: ApiClient, rooms: list[str]) -> dict:
    cases = []
    found = documents.find({"status": "indexed"}, {"filename": 1, "questions": 1, "space_id": 1})
    async for document in found.sort("filename", 1):
        questions = document.get("questions") or []
        cases += [(document, at, questions[at]) for at in sorted({0, len(questions) // 2})]

    async def answer(document: dict, question: str, earlier: str | None = None) -> dict:
        room = client.post("/chatrooms", json={"space_ids": [document["space_id"]]}).json()["id"]
        rooms.append(room)
        if earlier:
            ask(client, room, earlier)
        return await judged(ask(client, room, question))

    results = []
    for document, at, question in cases:
        for language in ("en", "id"):
            message = await answer(document, question[language])
            coverage = message.get("coverage") or {}
            cited = {citation["document_id"] for citation in message.get("citations", [])}
            results.append(
                {
                    "document": document["filename"],
                    "case": at,
                    "language": language,
                    "question": question[language],
                    "level": coverage.get("level"),
                    "missing": coverage.get("missing"),
                    "gap": bool(coverage.get("documents_lack_it")),
                    "cites_own": str(document["_id"]) in cited,
                    "answer_language": message.get("language"),
                }
            )
    switched = [
        (await answer(document, question["en"], EARLIER)).get("language")
        for document, _, question in cases[:2]
    ]
    pairs = defaultdict(dict)
    for result in results:
        pairs[result["document"], result["case"]][result["language"]] = result
    by_language = {
        language: [result for result in results if result["language"] == language]
        for language in ("en", "id")
    }
    return {
        "questions": len(results),
        "full": {k: sum(r["level"] == "full" for r in v) for k, v in by_language.items()},
        "cites_own": {k: sum(r["cites_own"] for r in v) for k, v in by_language.items()},
        "alike": sum(p["en"]["level"] == p["id"]["level"] for p in pairs.values()),
        "pairs": len(pairs),
        "gaps": sum(result["gap"] for result in results),
        "wrong_language": sum(r["answer_language"] != r["language"] for r in results),
        "english_after_indonesian": switched,
        "missed": [
            result
            for result in results
            if result["level"] != "full"
            or not result["cites_own"]
            or result["gap"]
            or result["answer_language"] != result["language"]
        ],
    }


def passed(report: dict) -> bool:
    each = report["questions"] // 2
    return (
        all(count >= FULL * each for count in report["full"].values())
        and all(count >= CITED * each for count in report["cites_own"].values())
        and report["alike"] >= ALIKE * report["pairs"]
        and report["gaps"] == 0
        and report["wrong_language"] == 0
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Ask billable questions.")
    if not parser.parse_args().live:
        parser.error("Pass --live to ask billable questions.")
    admin = login(os.environ["FIRST_ADMIN_EMAIL"], os.environ["FIRST_ADMIN_PASSWORD"])
    client, rooms = evaluation_user(admin), []
    try:
        report = asyncio.run(check(client, rooms))
    finally:
        for room in rooms:
            client.delete(f"/chatrooms/{room}").raise_for_status()
        account(admin, False)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(not passed(report))


if __name__ == "__main__":
    main()
