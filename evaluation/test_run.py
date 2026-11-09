# /// script
# requires-python = ">=3.13"
# dependencies = ["mlflow-skinny==3.18.0", "pandas==2.3.3", "httpx==0.28.1"]
# ///
"""Offline checks for indexing completion through the evaluation API client."""

import unittest
from unittest.mock import patch

import httpx

from run import wait_until_indexed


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
