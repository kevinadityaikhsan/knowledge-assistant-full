"""End-to-end flow against the running stack: accounts, documents, indexing, chat, citations.

Run with the stack up: uv run pytest -m integration
Admin credentials come from the repository's .env file.
"""

import io
import json
import time
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from pypdf import PdfWriter

pytestmark = pytest.mark.integration

API = "http://localhost:8000/api/v1"
ROOT_ENV = Path(__file__).resolve().parents[4] / ".env"


def _env() -> dict[str, str]:
    lines = ROOT_ENV.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def _docx(*paragraphs: str) -> bytes:
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-'
            'package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.wordprocessingml.document.main+xml"/></Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/'
            '2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>"
        ),
        "word/document.xml": (
            '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body>'
            + "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
            + "</w:body></w:document>"
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _client(email: str, password: str) -> httpx.Client:
    client = httpx.Client(base_url=API, timeout=300)
    response = client.post("/auth/login", json={"email": email, "password": password})
    response.raise_for_status()
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return client


def _events(stream: str) -> list[tuple[str, dict]]:
    events = []
    for block in stream.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def _wait_for(client: httpx.Client, document_id: str, statuses: set[str]) -> dict:
    deadline = time.time() + 600
    while time.time() < deadline:
        response = client.get(f"/documents/{document_id}")
        response.raise_for_status()
        document = response.json()
        if document["status"] in statuses:
            return document
        time.sleep(3)
    raise AssertionError(f"document {document_id} stayed {document['status']}")


def _disable_user(admin: httpx.Client, user_id: str) -> None:
    response = admin.patch(f"/users/{user_id}", json={"is_active": False})
    if response.status_code == 429:
        time.sleep(min(float(response.headers["Retry-After"]), 60))
        response = admin.patch(f"/users/{user_id}", json={"is_active": False})
    response.raise_for_status()


@pytest.fixture(scope="module")
def admin() -> Iterator[httpx.Client]:
    env = _env()
    with closing(_client(env["FIRST_ADMIN_EMAIL"], env["FIRST_ADMIN_PASSWORD"])) as client:
        yield client


@pytest.fixture(scope="module")
def user(admin: httpx.Client) -> Iterator[httpx.Client]:
    email = f"flow-{uuid.uuid4().hex[:8]}@example.com"
    created = admin.post(
        "/users", json={"email": email, "name": "Flow Tester", "department": "finance"}
    )
    assert created.status_code == 201
    with closing(_client(email, created.json()["temporary_password"])) as client:
        try:
            assert client.get("/chatrooms").json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"
            # The temporary-password sign-in already verified the old password.
            changed = client.post("/me/password", json={"new_password": "flow-password-1"})
            assert changed.status_code == 204
            again = client.post("/me/password", json={"new_password": "flow-password-2"})
            assert again.json()["error"]["code"] == "INVALID_CREDENTIALS"
            yield client
        finally:
            _disable_user(admin, created.json()["user"]["id"])


def test_document_to_cited_answer(admin: httpx.Client, user: httpx.Client) -> None:
    name = f"Flow Policy {uuid.uuid4().hex[:6]}"

    # A user's upload waits for review; the admin approves it and the worker indexes it.
    policy = _docx(
        f"{name}",
        "Reimbursement claims must be submitted within 30 days of the expense date.",
        "Claims above IDR 5,000,000 need approval from the Finance Manager.",
    )
    uploaded = user.post(
        "/documents",
        data={"space_id": "finance"},
        files={"file": (f"{name}.docx", policy, "application/octet-stream")},
    )
    assert uploaded.status_code == 201, uploaded.text
    first = uploaded.json()
    assert first["status"] == "pending_review"
    assert first["source_format"] == "docx"
    assert first["page_count"] >= 1
    assert "usage" in first

    approved = admin.post(f"/documents/{first['id']}/approve", json={})
    assert approved.json()["status"] == "queued"
    indexed = _wait_for(user, first["id"], {"indexed", "failed"})
    assert indexed["status"] == "indexed", indexed["processing"]["error"]
    stages = [stage["name"] for stage in indexed["processing"]["stages"]]
    assert stages == [
        "ocr",
        "summarize",
        "chunk",
        "embed",
        "extract",
        "merge",
        "write",
        "suggest",
        "conflicts",
        "finalize",
    ]
    assert indexed["summary"]
    assert indexed["knowledge"]["facts"] > 0
    assert indexed["usage"]["input_tokens"] > 0
    # It comes with the questions it answers, in English and Indonesian.
    assert indexed["questions"] and all(q["en"] and q["id"] for q in indexed["questions"])
    facts = user.get("/spaces/finance/facts", params={"document_id": first["id"]}).json()
    assert facts and all(f["document_id"] == first["id"] for f in facts)
    found = user.get("/spaces/finance/facts", params={"q": "reimbursement claims"}).json()
    assert any(f["document_id"] == first["id"] for f in found)

    # The answer cites the indexed document, and the citation opens its PDF.
    chatroom = user.post("/chatrooms", json={"title": "Flow"}).json()
    assert chatroom["space_ids"] == ["finance"]
    answer = user.post(
        f"/chatrooms/{chatroom['id']}/messages",
        json={"content": f"Within how many days must a claim be submitted under the {name}?"},
    )
    events = _events(answer.text)
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "status" and kinds[-1] == "done"
    assert "token" in kinds and "citations" in kinds
    citations = dict(events)["citations"]["citations"]
    assert any(c["document_id"] == first["id"] for c in citations)
    assert dict(events)["done"]["status"] == "completed"

    link = user.get(f"/documents/{first['id']}/file-link?page=1").json()
    assert link["url"].startswith("/api/v1/files/") and link["url"].endswith("#page=1")
    pdf = httpx.get(f"http://localhost:8000{link['url'].split('#')[0]}")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"

    history = user.get(f"/chatrooms/{chatroom['id']}/messages").json()["items"]
    assert [m["role"] for m in history] == ["assistant", "user"]
    assert history[0]["usage"]["cost_usd"] > 0
    # It suggests what to ask next from the cited document, and takes a reason with a thumbs-down.
    assert history[0]["suggestions"]
    rated = user.post(
        f"/messages/{history[0]['id']}/feedback", json={"rating": "down", "reason": "incomplete"}
    )
    assert rated.json()["reason"] == "incomplete"
    disliked = admin.get(
        "/insights/feedback", params={"rating": "down", "space_id": "finance"}
    ).json()
    assert any(item["message_id"] == history[0]["id"] for item in disliked)
    # A rating can be taken back.
    assert user.delete(f"/messages/{history[0]['id']}/feedback").status_code == 204
    undone = user.get(f"/chatrooms/{chatroom['id']}/messages", params={"limit": 1}).json()
    assert undone["items"][0]["feedback"] is None
    assert history[0]["reasoning_effort"] in ("low", "medium", "high")
    assert user.get("/me").json()["usage_today"]["cost_usd"] > 0

    # A request can set the reasoning effort of its answer.
    question = {"content": f"Who approves claims under the {name}?", "reasoning_effort": "high"}
    forced = _events(user.post(f"/chatrooms/{chatroom['id']}/messages", json=question).text)
    writing = [data for kind, data in forced if kind == "status" and data["step"] == "writing"]
    assert writing == [{"step": "writing", "effort": "high"}]
    latest = user.get(f"/chatrooms/{chatroom['id']}/messages", params={"limit": 1}).json()
    assert latest["items"][0]["reasoning_effort"] == "high"

    # A question about which documents exist is answered from the catalog, citing first pages.
    # The untitled chat gets a written title; the named one keeps its own.
    listing = user.post("/chatrooms", json={"space_ids": ["finance"]}).json()
    found = {"content": f"Is there a document about the {name}?"}
    listed = _events(user.post(f"/chatrooms/{listing['id']}/messages", json=found).text)
    groups = [data["citations"] for kind, data in listed if kind == "citations"]
    assert (first["id"], 1) in [(c["document_id"], c["page_start"]) for g in groups for c in g]
    titles = {c["id"]: c["title"] for c in user.get("/chatrooms").json()["items"]}
    assert titles[listing["id"]] not in ("New chat", found["content"])
    assert titles[chatroom["id"]] == "Flow"
    assert user.delete(f"/chatrooms/{listing['id']}").status_code == 204

    # A chat about one document answers from it alone, until its scope is lifted.
    scoped = user.post("/chatrooms", json={"document_ids": [first["id"]]}).json()
    assert scoped["space_ids"] == ["finance"]
    assert [d["id"] for d in scoped["documents"]] == [first["id"]]
    asked = {"content": "Who approves claims above IDR 5,000,000?"}
    only = _events(user.post(f"/chatrooms/{scoped['id']}/messages", json=asked).text)
    cited = [
        c["document_id"] for kind, data in only if kind == "citations" for c in data["citations"]
    ]
    assert cited and set(cited) == {first["id"]}
    # Asking what the document is about goes to the catalog, which stays within the limit too.
    about = {"content": "What is this document about?"}
    catalog = _events(user.post(f"/chatrooms/{scoped['id']}/messages", json=about).text)
    cited = [c["document_id"] for k, data in catalog if k == "citations" for c in data["citations"]]
    assert cited and set(cited) == {first["id"]}
    lifted = user.patch(f"/chatrooms/{scoped['id']}", json={"document_ids": []}).json()
    assert lifted["documents"] == []
    again = user.patch(f"/chatrooms/{scoped['id']}", json={"document_ids": [first["id"]]}).json()
    assert [d["id"] for d in again["documents"]] == [first["id"]]
    assert user.delete(f"/chatrooms/{scoped['id']}").status_code == 204

    # A question the documents don't cover reaches the admins' knowledge gaps.
    uncovered = f"How many days of study leave do employees get under the {name}?"
    user.post(f"/chatrooms/{chatroom['id']}/messages", json={"content": uncovered})
    deadline = time.time() + 60
    while time.time() < deadline:
        gaps = admin.get("/insights/gaps", params={"space_id": "finance", "days": 1}).json()
        if any(name in gap["question"] for gap in gaps):
            break
        time.sleep(2)
    assert any(name in gap["question"] for gap in gaps)

    # An inactive document stays listed but answers leave it out; activating brings it back.
    assert admin.post(f"/documents/{first['id']}/deactivate").json()["status"] == "inactive"
    both = [("status", "indexed"), ("status", "inactive"), ("q", name)]
    listed = user.get("/documents", params=both).json()["items"]
    assert [d["status"] for d in listed] == ["inactive"]
    question = {"content": f"Within how many days must a claim be submitted under the {name}?"}
    hidden = _events(user.post(f"/chatrooms/{chatroom['id']}/messages", json=question).text)
    citations = [data["citations"] for kind, data in hidden if kind == "citations"]
    assert first["id"] not in [c["document_id"] for group in citations for c in group]
    assert admin.post(f"/documents/{first['id']}/activate").json()["status"] == "indexed"

    # An admin's same-name upload needs confirmation, then replaces the indexed version.
    updated = _docx(f"{name}", "Reimbursement claims must be submitted within 14 days.")
    newer = admin.post(
        "/documents",
        data={"space_id": "finance"},
        files={"file": (f"{name}.docx", updated, "application/octet-stream")},
    ).json()
    assert newer["status"] == "pending_review"
    assert [ref["id"] for ref in newer["would_replace"]] == [first["id"]]
    unconfirmed = admin.post(f"/documents/{newer['id']}/approve", json={})
    assert unconfirmed.json()["error"]["code"] == "REPLACE_CONFIRMATION_REQUIRED"
    admin.post(
        f"/documents/{newer['id']}/approve",
        json={"replace_confirmed": True, "replacement_ids": [first["id"]]},
    )
    assert _wait_for(admin, newer["id"], {"indexed", "failed"})["status"] == "indexed"
    replaced = admin.get(f"/documents/{first['id']}").json()
    assert replaced["status"] == "replaced"
    assert replaced["replaced_by"] == newer["id"]
    # The new version says what changed: the deadline, and the approval rule it no longer has.
    current = admin.get(f"/documents/{newer['id']}").json()
    assert "compare" in [stage["name"] for stage in current["processing"]["stages"]]
    assert current["changes"]["previous"]["id"] == first["id"]
    assert {change["kind"] for change in current["changes"]["items"]} & {"changed", "removed"}
    assert [ref["id"] for ref in current["previous_versions"]] == [first["id"]]
    gone = user.get(f"/documents/{first['id']}/file-link")
    assert gone.json()["error"]["code"] == "DOCUMENT_REPLACED"

    # The graph holds what the current version states, each fact with its quote and page.
    graph = user.get("/spaces/finance/graph", params={"document_id": newer["id"]}).json()
    assert graph["nodes"]
    matches = user.get("/spaces/finance/entities", params={"q": "reimbursement claim"}).json()
    entities = [user.get(f"/spaces/finance/entities/{m['id']}").json() for m in matches]
    facts = [f for entity in entities for f in entity["facts"]]
    assert any(f["document_id"] == newer["id"] and f["quote"] and f["page"] == 1 for f in facts)
    assert not any(f["document_id"] == first["id"] for f in facts)

    # A document that sets the same deadline differently is flagged as a possible conflict,
    # which leaves the list once that document is gone.
    rival_name = f"Flow Rules {uuid.uuid4().hex[:6]}"
    rival_file = _docx(rival_name, "Reimbursement claims must be submitted within 7 days.")
    rival = admin.post(
        "/documents",
        data={"space_id": "finance"},
        files={"file": (f"{rival_name}.docx", rival_file, "application/octet-stream")},
    ).json()
    admin.post(f"/documents/{rival['id']}/approve", json={})
    assert _wait_for(admin, rival["id"], {"indexed", "failed"})["status"] == "indexed"
    conflicts = admin.get("/insights/conflicts", params={"space_id": "finance"}).json()
    pairs = [{s["document_id"] for s in c["statements"]} for c in conflicts]
    assert {newer["id"], rival["id"]} in pairs
    assert admin.delete(f"/documents/{rival['id']}").status_code == 204
    conflicts = admin.get("/insights/conflicts", params={"space_id": "finance"}).json()
    assert {newer["id"], rival["id"]} not in [
        {s["document_id"] for s in c["statements"]} for c in conflicts
    ]

    # Deleting removes the document's knowledge but keeps its record.
    assert admin.delete(f"/documents/{newer['id']}").status_code == 204
    assert admin.get(f"/documents/{newer['id']}").json()["status"] == "deleted"


def test_chatroom_rules(user: httpx.Client) -> None:
    created = [user.post("/chatrooms", json={}).json() for _ in range(5)]
    quota = user.post("/chatrooms", json={})
    assert quota.status_code == 409
    assert quota.json()["error"]["code"] == "CHATROOM_QUOTA_EXCEEDED"

    chatroom = next(c for c in created if "id" in c)
    no_space = user.patch(f"/chatrooms/{chatroom['id']}", json={"space_ids": []})
    assert no_space.json()["error"]["code"] == "SPACE_REQUIRED"

    refused = _events(
        user.post(f"/chatrooms/{chatroom['id']}/messages", json={"content": "???"}).text
    )
    assert refused[-1] == ("done", refused[-1][1]) and refused[-1][1]["status"] == "refused"

    for c in created:
        if "id" in c:
            assert user.delete(f"/chatrooms/{c['id']}").status_code == 204
    assert user.post("/chatrooms", json={}).status_code == 201
    # The count behind the quota matches the chatrooms the user has.
    listed = len(user.get("/chatrooms").json()["items"])
    assert user.get("/me").json()["quota"]["active_chatrooms"] == listed


def test_upload_slots(admin: httpx.Client, user: httpx.Client) -> None:
    def upload(client: httpx.Client, name: str) -> httpx.Response:
        return client.post(
            "/documents",
            data={"space_id": "hr"},
            files={"file": (f"{name}.pdf", _pdf(), "application/pdf")},
        )

    free = user.get("/me").json()["quota"]
    assert free["max_pending_uploads"] == 5
    names = [f"Slot {uuid.uuid4().hex[:6]}" for _ in range(5 - free["pending_uploads"])]
    pending = [upload(user, name).json() for name in names]
    assert all(d["status"] == "pending_review" for d in pending)
    assert user.get("/me").json()["quota"]["pending_uploads"] == 5

    full = upload(user, "One too many")
    assert full.status_code == 409
    assert full.json()["error"]["code"] == "UPLOAD_SLOTS_FULL"

    # Another user's pending upload is hidden from them; the uploader withdraws their own.
    email = f"other-{uuid.uuid4().hex[:8]}@example.com"
    other = admin.post("/users", json={"email": email, "name": "Other", "department": "hr"}).json()
    with closing(_client(email, other["temporary_password"])) as stranger:
        try:
            stranger.post(
                "/me/password",
                json={
                    "current_password": other["temporary_password"],
                    "new_password": "other-password-1",
                },
            )
            assert stranger.get(f"/documents/{pending[0]['id']}").status_code == 404
            assert stranger.delete(f"/documents/{pending[0]['id']}").status_code == 404
            listed = stranger.get("/documents", params={"status": "pending_review"}).json()
            assert pending[0]["id"] not in {d["id"] for d in listed["items"]}
        finally:
            _disable_user(admin, other["user"]["id"])
    assert user.delete(f"/documents/{pending[0]['id']}").status_code == 204
    assert user.get(f"/documents/{pending[0]['id']}").json()["status"] == "deleted"
    assert upload(user, "Fits again").status_code == 201

    # Admins have no slots, and a reviewed upload frees the uploader's slot.
    assert admin.get("/me").json()["quota"]["max_pending_uploads"] is None
    rejected = admin.post(f"/documents/{pending[1]['id']}/reject", json={"note": "Test"}).json()
    assert rejected["status"] == "rejected"
    assert user.get("/me").json()["quota"]["pending_uploads"] == 4
    assert user.delete(f"/documents/{pending[1]['id']}").json()["error"]["code"] == "INVALID_STATE"

    mine = user.get("/documents", params={"mine": True, "status": "pending_review"}).json()
    for document in mine["items"]:
        assert user.delete(f"/documents/{document['id']}").status_code == 204


def test_login_rate_limit() -> None:
    email = f"nobody-{uuid.uuid4().hex[:6]}@example.com"
    # The limit counts per clock minute, so the six requests start early in one.
    left = 60 - time.time() % 60
    if left < 10:
        time.sleep(left + 1)
    with httpx.Client(base_url=API) as client:
        codes = [
            client.post("/auth/login", json={"email": email, "password": "x"}).status_code
            for _ in range(6)
        ]
    assert codes[:5] == [401] * 5
    assert codes[5] == 429
