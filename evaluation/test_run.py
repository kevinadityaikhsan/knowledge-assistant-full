# /// script
# requires-python = ">=3.13"
# dependencies = ["mlflow-skinny==3.18.0", "pandas==2.3.3", "httpx==0.28.1"]
# ///
"""Offline checks for indexing completion through the evaluation API client."""

import json
import unittest
from unittest.mock import patch

import httpx

from run import ask, evaluation_user, wait_until_indexed


class ConversationTests(unittest.TestCase):
    def test_keepalives_do_not_interrupt_answer_reading(self) -> None:
        def answer(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                done = json.dumps({"message_id": "answer"})
                return httpx.Response(200, text=f": keepalive\n\nevent: done\ndata: {done}\n\n")
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "answer",
                            "content": "Allowed",
                            "status": "completed",
                            "reasoning_effort": "low",
                            "citations": [],
                            "latency": {"first_token_ms": 100},
                            "usage": {"cost_usd": 0.001},
                        }
                    ]
                },
            )

        with httpx.Client(
            base_url="http://fixture", transport=httpx.MockTransport(answer)
        ) as client:
            self.assertEqual(ask(client, "room", "Question", None)["response"], "Allowed")

    def test_an_incomplete_answer_stops_evaluation(self) -> None:
        with (
            httpx.Client(
                base_url="http://fixture",
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, text=": keepalive\n\n"),
                ),
            ) as client,
            self.assertRaisesRegex(RuntimeError, "without completion"),
        ):
            ask(client, "room", "Question", None)

    def test_evaluation_resets_only_its_account_and_disables_shared_memory(self) -> None:
        paths = []

        def answer(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.method == "GET":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {"id": "person", "email": "person@example.com"},
                            {"id": "evaluation", "email": "evaluation-routed@example.com"},
                        ]
                    },
                )
            return httpx.Response(200, json={"temporary_password": "temporary"})

        def account(request: httpx.Request) -> httpx.Response:
            if request.method == "PATCH":
                self.assertEqual(json.loads(request.content), {"enabled": False})
                self.assertEqual(request.url.path, "/me/memories/settings")
            return httpx.Response(204)

        with (
            httpx.Client(base_url="http://fixture", transport=httpx.MockTransport(answer)) as admin,
            httpx.Client(
                base_url="http://fixture", transport=httpx.MockTransport(account)
            ) as client,
            patch("run.login", return_value=client),
        ):
            self.assertIs(evaluation_user(admin, "routed"), client)
        self.assertEqual(paths, ["/users", "/users/evaluation/reset-password"])


class IndexingTests(unittest.TestCase):
    def test_waits_for_exact_ids_without_owner_or_page_filters(self) -> None:
        paths = []
        states = iter(["processing", "indexed", "indexed"])

        def answer(request: httpx.Request) -> httpx.Response:
            self.assertFalse(request.url.query)
            paths.append(request.url.path)
            return httpx.Response(
                200, json={"id": request.url.path.rsplit("/", 1)[-1], "status": next(states)}
            )

        with (
            httpx.Client(
                base_url="http://fixture", transport=httpx.MockTransport(answer)
            ) as client,
            patch("run.time.sleep"),
        ):
            wait_until_indexed(client, ["foreign", "older"])
        self.assertEqual(paths, ["/documents/foreign", "/documents/older", "/documents/foreign"])

    def test_failed_indexing_reports_the_document_error(self) -> None:
        with (
            httpx.Client(
                base_url="http://fixture",
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(
                        200,
                        json={
                            "status": "failed",
                            "filename": "A.pdf",
                            "processing": {"error": "OCR failed"},
                        },
                    )
                ),
            ) as client,
            patch("run.time.sleep"),
            self.assertRaisesRegex(RuntimeError, "A.pdf: OCR failed"),
        ):
            wait_until_indexed(client, ["document"])

    def test_failed_read_is_not_treated_as_an_empty_list(self) -> None:
        with (
            httpx.Client(
                base_url="http://fixture",
                transport=httpx.MockTransport(lambda _: httpx.Response(503)),
            ) as client,
            patch("run.time.sleep"),
            self.assertRaises(httpx.HTTPStatusError),
        ):
            wait_until_indexed(client, ["document"])

    def test_unfinished_indexing_has_a_deadline(self) -> None:
        with (
            httpx.Client(
                base_url="http://fixture",
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, json={"status": "queued"})
                ),
            ) as client,
            patch("run.time") as clock,
            self.assertRaisesRegex(TimeoutError, "document"),
        ):
            clock.time.side_effect = [0, 0, 901]
            wait_until_indexed(client, ["document"])


if __name__ == "__main__":
    unittest.main()
