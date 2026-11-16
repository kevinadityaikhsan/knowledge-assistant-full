import pytest
from bson import ObjectId

from knowledge_assistant.auth import tokens
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now

USER = {"_id": ObjectId(), "role": "user", "group_id": "default", "password_changed_at": now()}


def test_access_token_round_trip() -> None:
    claims = tokens.read_access_token(tokens.access_token(USER))
    assert claims["sub"] == str(USER["_id"])
    assert claims["group"] == "default"
    assert claims["pwd"] == tokens.password_stamp(USER)


def test_file_token_is_not_an_access_token() -> None:
    with pytest.raises(ApiError) as caught:
        tokens.read_access_token(tokens.file_token("doc-1"))
    assert caught.value.code == "UNAUTHORIZED"


def test_expired_access_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "access_token_minutes", -1)
    with pytest.raises(ApiError) as caught:
        tokens.read_access_token(tokens.access_token(USER))
    assert caught.value.code == "TOKEN_EXPIRED"


def test_file_token_round_trip_and_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    assert tokens.read_file_token(tokens.file_token("doc-1")) == "doc-1"
    monkeypatch.setattr(settings, "file_link_minutes", -1)
    with pytest.raises(ApiError) as caught:
        tokens.read_file_token(tokens.file_token("doc-1"))
    assert caught.value.code == "LINK_EXPIRED"


def test_refresh_token_hash_matches() -> None:
    raw, digest = tokens.new_refresh_token()
    assert tokens.hash_refresh_token(raw) == digest
    assert raw != digest
