"""The servers' side of the connections their callers reuse, checked against the running stack."""

import time
from contextlib import closing
from http.client import HTTPConnection

import pytest

pytestmark = pytest.mark.integration

SERVERS = {
    "api": (8000, "/api/v1/health"),
    "embedding": (8010, "/health"),
    "litellm": (4000, "/health/liveliness"),
    "mem0": (8888, "/health"),
}
# httpx and the OpenAI client reuse a connection that has been idle for up to 5 seconds.
IDLE_SECONDS = 6


def test_every_server_outlasts_the_idle_connections_its_callers_reuse() -> None:
    connections = {name: HTTPConnection("127.0.0.1", port) for name, (port, _) in SERVERS.items()}
    closed = []
    for name, connection in connections.items():
        connection.request("GET", SERVERS[name][1])
        connection.getresponse().read()
    time.sleep(IDLE_SECONDS)
    for name, connection in connections.items():
        with closing(connection):
            try:
                connection.request("GET", SERVERS[name][1])
                connection.getresponse().read()
            except ConnectionError:
                closed.append(name)
    assert closed == []
