# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx==0.28.1"]
# ///
"""Offline checks for evaluation session renewal and replay."""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

import httpx

from client import ApiClient, read_events


class EventTests(unittest.TestCase):
    def test_keepalives_and_empty_packets_preserve_event_order(self) -> None:
        stream = (
            ': keepalive\n\nevent: status\ndata: {"step":"writing"}\n\n'
            ': still connected\n\n\nevent: done\ndata: {"status":"completed"}\n\n'
        )
        self.assertEqual(
            read_events(stream),
            [("status", {"step": "writing"}), ("done", {"status": "completed"})],
        )


class SessionTests(unittest.TestCase):
    def test_concurrent_expiry_rotates_once_and_replays_multipart(self) -> None:
        arrived = threading.Barrier(2)
        refreshes = []
        bodies = []

        def answer(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.host, "fixture")
            if request.url.path.endswith("/auth/refresh"):
                self.assertIn("refresh_token=fixture", request.headers["cookie"])
                refreshes.append(request)
                return httpx.Response(200, json={"access_token": "new"})
            bodies.append((request.headers["Authorization"], request.content))
            if request.headers["Authorization"] == "Bearer old":
                arrived.wait(timeout=5)
                return httpx.Response(401, json={"error": {"code": "TOKEN_EXPIRED"}})
            return httpx.Response(201, json={"id": "document"})

        with ApiClient(
            base_url="http://fixture/api/v1", transport=httpx.MockTransport(answer)
        ) as session:
            session.headers["Authorization"] = "Bearer old"
            session.cookies.set("refresh_token", "fixture", path="/api/v1/auth")

            def upload(_: int) -> httpx.Response:
                return session.post("/documents", files={"file": ("A.pdf", b"%PDF fixture")})

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual([r.status_code for r in pool.map(upload, range(2))], [201, 201])
        self.assertEqual(len(refreshes), 1)
        self.assertCountEqual(
            [body for token, body in bodies if token == "Bearer old"],
            [body for token, body in bodies if token == "Bearer new"],
        )

    def test_revoked_refresh_does_not_retry_the_action(self) -> None:
        calls = []

        def answer(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            code = (
                "SESSION_EXPIRED" if request.url.path.endswith("/auth/refresh") else "TOKEN_EXPIRED"
            )
            return httpx.Response(401, json={"error": {"code": code}})

        with ApiClient(transport=httpx.MockTransport(answer)) as session:
            session.headers["Authorization"] = "Bearer old"
            with self.assertRaises(httpx.HTTPStatusError):
                session.get("/documents")
        self.assertEqual(calls, ["/api/v1/documents", "/api/v1/auth/refresh"])

    def test_other_unauthorized_responses_do_not_renew(self) -> None:
        calls = []

        def answer(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            return httpx.Response(401, json={"error": {"code": "INVALID_CREDENTIALS"}})

        with ApiClient(transport=httpx.MockTransport(answer)) as session:
            self.assertEqual(session.post("/auth/login").status_code, 401)
        self.assertEqual(calls, ["/api/v1/auth/login"])

    def test_a_replayed_expired_token_stops_after_one_renewal(self) -> None:
        calls = []

        def answer(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            if request.url.path.endswith("/auth/refresh"):
                return httpx.Response(200, json={"access_token": "new"})
            return httpx.Response(401, json={"error": {"code": "TOKEN_EXPIRED"}})

        with ApiClient(transport=httpx.MockTransport(answer)) as session:
            session.headers["Authorization"] = "Bearer old"
            self.assertEqual(session.get("/documents").status_code, 401)
        self.assertEqual(calls, ["/api/v1/documents", "/api/v1/auth/refresh", "/api/v1/documents"])


if __name__ == "__main__":
    unittest.main()
