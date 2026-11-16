from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pymongo import ASCENDING, DESCENDING

from knowledge_assistant.auth.tokens import password_stamp
from knowledge_assistant.chatrooms.router import ChatroomUpdate
from knowledge_assistant.documents.router import RejectBody, _sort
from knowledge_assistant.documents.service import can_see, visible_to
from knowledge_assistant.users.router import (
    UserCreate,
    UserUpdate,
    _signed_in_with_temporary_password,
)


@pytest.mark.parametrize(
    "model,fields",
    [
        (UserCreate, {"name": "  ", "email": "person@example.com", "group_id": "default"}),
        (UserUpdate, {"name": "  "}),
        (ChatroomUpdate, {"title": "  "}),
        (RejectBody, {"note": "  "}),
    ],
)
def test_visible_names_and_required_notes_cannot_be_blank(model: type, fields: dict) -> None:
    with pytest.raises(ValueError):
        model(**fields)


def test_queues_list_oldest_first_and_the_rest_newest_first() -> None:
    assert _sort(["pending_review"]) == [("uploaded_at", ASCENDING), ("_id", ASCENDING)]
    assert _sort(["queued", "processing"])[0] == ("processing.queued_at", ASCENDING)
    assert _sort(["indexed"])[0] == ("processing.finished_at", DESCENDING)
    assert _sort(["indexed", "pending_review"])[0] == ("uploaded_at", DESCENDING)
    assert _sort([])[0] == ("uploaded_at", DESCENDING)


def test_users_see_the_knowledge_base_and_their_own_uploads_and_admins_see_all() -> None:
    admin, user = {"_id": 1, "role": "admin"}, {"_id": 2, "role": "user"}

    def document(status: str, uploader: int) -> dict:
        return {"status": status, "uploaded_by": {"user_id": uploader}}

    for status in ("indexed", "inactive", "replaced"):
        assert can_see(user, document(status, 3))
    for status in ("pending_review", "queued", "processing", "failed", "rejected", "deleted"):
        assert can_see(user, document(status, 2))
        assert not can_see(user, document(status, 3))
        assert can_see(admin, document(status, 3))
    assert visible_to(admin) == {}
    assert visible_to(user)["$or"][1] == {"uploaded_by.user_id": 2}


def test_only_a_session_that_signed_in_with_the_temporary_password_skips_it() -> None:
    def user(must_change: bool, microsecond: int) -> dict:
        changed = datetime(2026, 10, 16, 8, 0, 0, microsecond, tzinfo=UTC)
        return {"must_change_password": must_change, "password_changed_at": changed}

    def session(signed_in_under: dict) -> SimpleNamespace:
        return SimpleNamespace(
            state=SimpleNamespace(password_stamp=password_stamp(signed_in_under))
        )

    # The reset lands later in the same second as a token issued under the old password.
    before, reset = user(False, 100_000), user(True, 900_000)
    assert _signed_in_with_temporary_password(reset, session(reset))
    assert not _signed_in_with_temporary_password(reset, session(before))
    assert not _signed_in_with_temporary_password(user(False, 900_000), session(reset))
