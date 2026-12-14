"""The end-to-end flow against the running stack, run with `uv run pytest -m integration`."""

import io
import os
import time
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from evaluation.client import ApiClient, read_events
from pypdf import PdfWriter

pytestmark = pytest.mark.integration

API = os.environ.get("INTEGRATION_API_URL", "http://localhost:8000/api/v1")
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
    client = ApiClient(base_url=API)
    response = client.post("/auth/login", json={"email": email, "password": password})
    response.raise_for_status()
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return client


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


# The fixed accounts each run reuses, so repeated runs add none.
FLOW_EMAIL, OTHER_EMAIL = "flow@example.com", "flow-other@example.com"
LIVE = ["pending_review", "queued", "indexed", "inactive", "failed"]


def _account(admin: httpx.Client, email: str, name: str) -> tuple[str, str]:
    """The fixed test account, created once and reactivated with a temporary password after."""
    found = admin.get("/users", params={"q": email}).json()["items"]
    account = next((item for item in found if item["email"] == email), None)
    if account is None:
        created = admin.post("/users", json={"email": email, "name": name, "group_id": "default"})
        assert created.status_code == 201, created.text
        return created.json()["user"]["id"], created.json()["temporary_password"]
    admin.patch(f"/users/{account['id']}", json={"is_active": True, "group_id": "default"})
    reset = admin.post(f"/users/{account['id']}/reset-password", json={})
    return account["id"], reset.json()["temporary_password"]


def _delete_chatrooms(client: httpx.Client) -> None:
    while rooms := client.get("/chatrooms", params={"limit": 100}).json()["items"]:
        for room in rooms:
            client.delete(f"/chatrooms/{room['id']}")


def _delete_documents(admin: httpx.Client, space_id: str, uploader: str | None = None) -> None:
    """Deletes the live documents a run left in a space, or only one uploader's there."""
    params = {"space_id": space_id, "status": LIVE, "limit": 100}
    for document in admin.get("/documents", params=params).json()["items"]:
        if uploader is None or document["uploaded_by"]["user_id"] == uploader:
            admin.delete(f"/documents/{document['id']}")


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
def user(admin: httpx.Client, catalogs: dict[str, str]) -> Iterator[httpx.Client]:
    """The flow account, set up after the run's catalogs so its chats are gone before them."""
    user_id, temporary = _account(admin, FLOW_EMAIL, "Flow Tester")
    with closing(_client(FLOW_EMAIL, temporary)) as client:
        try:
            assert client.get("/chatrooms").json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"
            # The temporary-password sign-in already verified the old password.
            changed = client.post("/me/password", json={"new_password": "flow-password-1"})
            assert changed.status_code == 204
            again = client.post("/me/password", json={"new_password": "flow-password-2"})
            assert again.json()["error"]["code"] == "INVALID_CREDENTIALS"
            client.patch("/me/memories/settings", json={"enabled": False}).raise_for_status()
            yield client
        finally:
            _delete_chatrooms(client)
            _delete_documents(admin, "default", user_id)
            _disable_user(admin, user_id)


@pytest.fixture(scope="module")
def catalogs(admin: httpx.Client) -> Iterator[dict[str, str]]:
    """A space and a group for this run, deleted with the space's documents afterwards."""
    name = f"Integration {uuid.uuid4().hex[:8]}"
    result = {}
    for kind in ("spaces", "groups"):
        response = admin.post(f"/{kind}", json={"name": name})
        assert response.status_code == 201, response.text
        result[kind] = response.json()["id"]
    yield result
    _delete_documents(admin, result["spaces"])
    found = admin.get("/users", params={"q": FLOW_EMAIL}).json()["items"]
    for account in found:
        admin.patch(f"/users/{account['id']}", json={"group_id": "default"})
    for kind in ("spaces", "groups"):
        deleted = admin.delete(f"/{kind}/{result[kind]}")
        assert deleted.status_code == 204, deleted.text


def test_catalog_management(
    admin: httpx.Client, user: httpx.Client, catalogs: dict[str, str]
) -> None:
    account = user.get("/me").json()["user"]
    assert account["group_id"] == "default"
    for kind in ("spaces", "groups"):
        assert any(item["id"] == "default" for item in user.get(f"/{kind}").json())
        assert user.post(f"/{kind}", json={"name": "Unauthorized"}).status_code == 403
        assert (
            user.patch(f"/{kind}/{catalogs[kind]}", json={"name": "Unauthorized"}).status_code
            == 403
        )
        assert admin.patch(f"/{kind}/default", json={"name": "Other"}).status_code == 409
        renamed = admin.patch(
            f"/{kind}/{catalogs[kind]}", json={"name": f"{kind} {catalogs[kind]}"}
        )
        assert renamed.status_code == 200
        assert renamed.json()["id"] == catalogs[kind]
        duplicate = admin.post(f"/{kind}", json={"name": renamed.json()["name"].upper()})
        assert duplicate.status_code == 409
        # A catalog still in use, or the Default entry, cannot be deleted.
        assert admin.delete(f"/{kind}/default").status_code == 409
    assignment = {"group_id": catalogs["groups"]}
    assert user.patch(f"/users/{account['id']}", json=assignment).status_code == 403
    assert admin.patch(f"/users/{account['id']}", json=assignment).status_code == 200
    assert user.get("/me").json()["user"]["group_id"] == catalogs["groups"]
    invalid = admin.patch(f"/users/{account['id']}", json={"group_id": "not-configured"})
    assert invalid.status_code == 404
    assert user.get("/me").json()["user"]["group_id"] == catalogs["groups"]


def test_document_to_cited_answer(
    admin: httpx.Client, user: httpx.Client, catalogs: dict[str, str]
) -> None:
    space = catalogs["spaces"]
    name = f"Flow Policy {uuid.uuid4().hex[:6]}"

    # A user's upload waits for review until the admin approves it for indexing.
    policy = _docx(
        f"{name}",
        "Reimbursement claims must be submitted within 30 days of the expense date.",
        "Claims above IDR 5,000,000 need approval from the Finance Manager.",
    )
    uploaded = user.post(
        "/documents",
        data={"space_id": space},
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
    # Embedding finishes alongside the summary and extraction.
    assert sorted(stages) == sorted(
        [
            "ocr",
            "chunk",
            "embed",
            "summarize",
            "extract",
            "merge",
            "write",
            "suggest",
            "conflicts",
            "finalize",
        ]
    )
    assert indexed["summary"]
    assert indexed["knowledge"]["facts"] > 0
    assert indexed["usage"]["input_tokens"] > 0
    # It comes with the questions it answers, in English and Indonesian.
    assert indexed["questions"] and all(q["en"] and q["id"] for q in indexed["questions"])
    facts = user.get(f"/spaces/{space}/facts", params={"document_id": first["id"]}).json()
    assert facts and all(f["document_id"] == first["id"] for f in facts)
    found = user.get(f"/spaces/{space}/facts", params={"q": "reimbursement claims"}).json()
    assert any(f["document_id"] == first["id"] for f in found)

    # The answer cites the indexed document, and the citation opens its PDF.
    chatroom = user.post("/chatrooms", json={"title": "Flow", "space_ids": [space]}).json()
    assert chatroom["space_ids"] == [space]
    answer = user.post(
        f"/chatrooms/{chatroom['id']}/messages",
        json={"content": f"Within how many days must a claim be submitted under the {name}?"},
    )
    events = read_events(answer.text)
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "accepted" and kinds[-1] == "done"
    assert dict(events)["accepted"]["user_message_id"] == dict(events)["done"]["user_message_id"]
    assert "token" in kinds and "citations" in kinds
    citations = dict(events)["citations"]["citations"]
    assert any(c["document_id"] == first["id"] for c in citations)
    assert dict(events)["done"]["status"] == "completed"

    link = user.get(f"/documents/{first['id']}/file-link?page=1").json()
    assert link["url"].startswith("/api/v1/files/") and link["url"].endswith("#page=1")
    pdf = httpx.get(str(httpx.URL(API).join(link["url"].split("#")[0])))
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
    disliked = admin.get("/insights/feedback", params={"rating": "down", "space_id": space}).json()
    assert any(item["message_id"] == history[0]["id"] for item in disliked)
    # A rating can be taken back.
    assert user.delete(f"/messages/{history[0]['id']}/feedback").status_code == 204
    undone = user.get(f"/chatrooms/{chatroom['id']}/messages", params={"limit": 1}).json()
    assert undone["items"][0]["feedback"] is None
    assert history[0]["reasoning_effort"] in ("low", "medium", "high")
    assert user.get("/me").json()["usage_today"]["cost_usd"] > 0

    # A request can set the reasoning effort of its answer.
    question = {"content": f"Who approves claims under the {name}?", "reasoning_effort": "high"}
    forced = read_events(user.post(f"/chatrooms/{chatroom['id']}/messages", json=question).text)
    # Each search made while writing starts another writing step.
    steps = [data for kind, data in forced if kind == "status"]
    assert {step["effort"] for step in steps if step["step"] == "writing"} == {"high"}
    latest = user.get(f"/chatrooms/{chatroom['id']}/messages", params={"limit": 1}).json()
    assert latest["items"][0]["reasoning_effort"] == "high"

    # A question about which documents exist is answered from the catalog, citing first pages.
    listing = user.post("/chatrooms", json={"space_ids": [space]}).json()
    found = {"content": f"Is there a document about the {name}?"}
    listed = read_events(user.post(f"/chatrooms/{listing['id']}/messages", json=found).text)
    groups = [data["citations"] for kind, data in listed if kind == "citations"]
    assert (first["id"], 1) in [(c["document_id"], c["page_start"]) for g in groups for c in g]
    titles = {c["id"]: c["title"] for c in user.get("/chatrooms").json()["items"]}
    assert titles[listing["id"]] not in ("New chat", found["content"])
    assert titles[chatroom["id"]] == "Flow"
    assert user.delete(f"/chatrooms/{listing['id']}").status_code == 204

    # A chat about one document answers from it alone, until its scope is lifted.
    scoped = user.post("/chatrooms", json={"document_ids": [first["id"]]}).json()
    assert scoped["space_ids"] == [space]
    assert [d["id"] for d in scoped["documents"]] == [first["id"]]
    asked = {"content": "Who approves claims above IDR 5,000,000?"}
    only = read_events(user.post(f"/chatrooms/{scoped['id']}/messages", json=asked).text)
    cited = [
        c["document_id"] for kind, data in only if kind == "citations" for c in data["citations"]
    ]
    assert cited and set(cited) == {first["id"]}
    # Asking what the document is about goes to the catalog, which stays within the limit too.
    about = {"content": "What is this document about?"}
    catalog = read_events(user.post(f"/chatrooms/{scoped['id']}/messages", json=about).text)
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
        gaps = admin.get("/insights/gaps", params={"space_id": space, "days": 1}).json()
        if any(name in " ".join(gap["questions"]) for gap in gaps):
            break
        time.sleep(2)
    assert any(name in " ".join(gap["questions"]) for gap in gaps)

    # An inactive document stays listed but out of answers until it is activated.
    assert admin.post(f"/documents/{first['id']}/deactivate").json()["status"] == "inactive"
    both = [("status", "indexed"), ("status", "inactive"), ("q", name)]
    listed = user.get("/documents", params=both).json()["items"]
    assert [d["status"] for d in listed] == ["inactive"]
    question = {"content": f"Within how many days must a claim be submitted under the {name}?"}
    hidden = read_events(user.post(f"/chatrooms/{chatroom['id']}/messages", json=question).text)
    citations = [data["citations"] for kind, data in hidden if kind == "citations"]
    assert first["id"] not in [c["document_id"] for group in citations for c in group]
    assert admin.post(f"/documents/{first['id']}/activate").json()["status"] == "indexed"

    # An upload that names the document it replaces needs confirmation, whatever its own name.
    updated = _docx(f"{name}", "Reimbursement claims must be submitted within 14 days.")
    newer = admin.post(
        "/documents",
        data={"space_id": space, "replaces": first["id"]},
        files={"file": (f"Second edition {name}.docx", updated, "application/octet-stream")},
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
    graph = user.get(f"/spaces/{space}/graph", params={"document_id": newer["id"]}).json()
    assert graph["nodes"]
    matches = user.get(f"/spaces/{space}/entities", params={"q": "reimbursement claim"}).json()
    entities = [user.get(f"/spaces/{space}/entities/{m['id']}").json() for m in matches]
    facts = [f for entity in entities for f in entity["facts"]]
    assert any(f["document_id"] == newer["id"] and f["quote"] and f["page"] == 1 for f in facts)
    assert not any(f["document_id"] == first["id"] for f in facts)

    # A document setting the same deadline differently is a conflict until it is removed.
    rival_name = f"Flow Rules {uuid.uuid4().hex[:6]}"
    rival_file = _docx(rival_name, "Reimbursement claims must be submitted within 7 days.")
    rival = admin.post(
        "/documents",
        data={"space_id": space},
        files={"file": (f"{rival_name}.docx", rival_file, "application/octet-stream")},
    ).json()
    admin.post(f"/documents/{rival['id']}/approve", json={})
    assert _wait_for(admin, rival["id"], {"indexed", "failed"})["status"] == "indexed"
    conflicts = admin.get("/insights/conflicts", params={"space_id": space}).json()
    pairs = [{s["document_id"] for s in c["statements"]} for c in conflicts]
    assert {newer["id"], rival["id"]} in pairs
    assert admin.delete(f"/documents/{rival['id']}").status_code == 204
    conflicts = admin.get("/insights/conflicts", params={"space_id": space}).json()
    assert {newer["id"], rival["id"]} not in [
        {s["document_id"] for s in c["statements"]} for c in conflicts
    ]

    # Deleting removes the document's knowledge but keeps its record.
    assert admin.delete(f"/documents/{newer['id']}").status_code == 204
    assert admin.get(f"/documents/{newer['id']}").json()["status"] == "deleted"


def test_chatroom_rules(user: httpx.Client) -> None:
    created = [user.post("/chatrooms", json={}).json() for _ in range(7)]
    assert all("id" in room for room in created)
    # A chat that names no space searches every space, Default included.
    every = created[0]["space_ids"]
    assert "default" in every and all(room["space_ids"] == every for room in created)

    chatroom = next(c for c in created if "id" in c)
    narrowed = user.patch(f"/chatrooms/{chatroom['id']}", json={"space_ids": ["default"]})
    assert narrowed.json()["space_ids"] == ["default"]
    widened = user.patch(f"/chatrooms/{chatroom['id']}", json={"space_ids": []})
    assert widened.json()["space_ids"] == every

    refused = read_events(
        user.post(f"/chatrooms/{chatroom['id']}/messages", json={"content": "???"}).text
    )
    assert refused[-1] == ("done", refused[-1][1]) and refused[-1][1]["status"] == "refused"

    for c in created:
        if "id" in c:
            assert user.delete(f"/chatrooms/{c['id']}").status_code == 204
    assert user.post("/chatrooms", json={}).status_code == 201
    # Account totals count active rooms independently of list pages.
    listed = len(user.get("/chatrooms").json()["items"])
    assert user.get("/me").json()["quota"]["active_chatrooms"] == listed


def test_upload_slots(admin: httpx.Client, user: httpx.Client) -> None:
    def upload(client: httpx.Client, name: str) -> httpx.Response:
        return client.post(
            "/documents",
            data={"space_id": "default"},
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

    # Another user's pending upload is hidden from them, and the uploader withdraws their own.
    other_id, temporary = _account(admin, OTHER_EMAIL, "Other")
    with closing(_client(OTHER_EMAIL, temporary)) as stranger:
        try:
            stranger.post(
                "/me/password",
                json={"current_password": temporary, "new_password": "other-password-1"},
            )
            assert stranger.get(f"/documents/{pending[0]['id']}").status_code == 404
            assert stranger.delete(f"/documents/{pending[0]['id']}").status_code == 404
            listed = stranger.get("/documents", params={"status": "pending_review"}).json()
            assert pending[0]["id"] not in {d["id"] for d in listed["items"]}
        finally:
            _disable_user(admin, other_id)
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


def _commented_docx(text: str, comment: str) -> bytes:
    """A Word document whose one paragraph carries a reviewer's comment."""
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    main = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-'
            'package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/word/document.xml" ContentType="{main}.document.main+xml"/>'
            f'<Override PartName="/word/comments.xml" ContentType="{main}.comments+xml"/></Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/'
            f'2006/relationships"><Relationship Id="rId1" Type="{office}/officeDocument" '
            'Target="word/document.xml"/></Relationships>'
        ),
        "word/_rels/document.xml.rels": (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/'
            f'2006/relationships"><Relationship Id="rId1" Type="{office}/comments" '
            'Target="comments.xml"/></Relationships>'
        ),
        "word/document.xml": (
            f'<?xml version="1.0"?><w:document {w}><w:body><w:p><w:commentRangeStart w:id="0"/>'
            f'<w:r><w:t>{text}</w:t></w:r><w:commentRangeEnd w:id="0"/>'
            '<w:r><w:commentReference w:id="0"/></w:r></w:p></w:body></w:document>'
        ),
        "word/comments.xml": (
            f'<?xml version="1.0"?><w:comments {w}><w:comment w:id="0" w:author="Reviewer">'
            f"<w:p><w:r><w:t>{comment}</w:t></w:r></w:p></w:comment></w:comments>"
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_word_previews_leave_out_comments_and_tracked_changes_are_refused(
    admin: httpx.Client, user: httpx.Client, catalogs: dict[str, str]
) -> None:
    from pypdf import PdfReader

    space, name = catalogs["spaces"], f"Commented {uuid.uuid4().hex[:6]}"
    data = _commented_docx("Pupils must attend every session.", "Reviewer only remark")
    uploaded = user.post(
        "/documents",
        data={"space_id": space},
        files={"file": (f"{name}.docx", data, "application/octet-stream")},
    )
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    try:
        link = user.get(f"/documents/{document['id']}/file-link").json()["url"].split("#")[0]
        pdf = user.get(API.removesuffix("/api/v1") + link)
        text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf.content)).pages)
        assert "Pupils must attend every session." in text
        assert "Reviewer only remark" not in text
    finally:
        admin.post(f"/documents/{document['id']}/reject", json={"note": "Integration check"})
    deleted = '<w:del w:id="1" w:author="Reviewer"><w:r><w:delText>never</w:delText></w:r></w:del>'
    tracked = _docx(f"Pupils attend.</w:t></w:r>{deleted}<w:r><w:t>")
    refused = user.post(
        "/documents",
        data={"space_id": space},
        files={"file": (f"{name} revised.docx", tracked, "application/octet-stream")},
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "DOCUMENT_HAS_REVISIONS"
