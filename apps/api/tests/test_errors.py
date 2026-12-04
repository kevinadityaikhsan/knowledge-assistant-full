"""How the API answers when something it depends on fails."""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable
from pymongo.errors import ServerSelectionTimeoutError
from redis.exceptions import ConnectionError as RedisDown

from knowledge_assistant.shared.errors import install_error_handlers


@pytest.mark.parametrize(
    ("raised", "status", "code"),
    [
        (RedisDown("refused"), 503, "SERVICE_UNAVAILABLE"),
        (ServerSelectionTimeoutError("no server"), 503, "SERVICE_UNAVAILABLE"),
        (ServiceUnavailable("no route"), 503, "SERVICE_UNAVAILABLE"),
        (httpx.ConnectError("refused"), 503, "SERVICE_UNAVAILABLE"),
        (ValueError("a defect"), 500, "INTERNAL_ERROR"),
    ],
)
def test_a_service_that_is_down_is_told_apart_from_a_defect(
    raised: Exception, status: int, code: str
) -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/")
    def fail() -> None:
        raise raised

    reply = TestClient(app, raise_server_exceptions=False).get("/")
    assert (reply.status_code, reply.json()["error"]["code"]) == (status, code)
