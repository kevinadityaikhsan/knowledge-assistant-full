# /// script
# requires-python = ">=3.13"
# dependencies = ["mlflow-skinny==3.18.0", "pandas==2.3.3", "httpx==0.28.1"]
# ///
"""Offline checks for indexing completion through the evaluation API client."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
from mlflow.genai.utils.data_validation import check_model_prediction
from mlflow.genai.utils.trace_utils import NoOpTracerPatcher

import run
from corpus import resolve_spaces
from run import (
    _cited,
    _precision,
    ask,
    cites_expected_pages,
    dataset,
    evaluation_user,
    index_documents,
    wait_until_indexed,
)


class CitationTests(unittest.TestCase):
    def test_expected_cells_require_matching_sheet_and_complete_coverage(self) -> None:
        source = {
            "document": "Rates.xlsx",
            "page": 2,
            "sheet": "Rates",
            "cells": {"I28": 4, "I50": 10.1},
        }
        citation = {
            "filename": "Rates.xlsx",
            "page_start": 2,
            "page_end": 2,
            "worksheet": "Rates",
            "cell_range": "I28:I39",
        }
        self.assertFalse(_cited([citation], source))
        self.assertTrue(_cited([citation, {**citation, "cell_range": "I50:I50"}], source))
        self.assertFalse(
            _cited([{**citation, "worksheet": "Other", "cell_range": "A1:Z99"}], source)
        )

    def test_optional_context_does_not_require_a_citation_for_abstention(self) -> None:
        source = {"document": "Report.pdf", "page": 1}
        expected = {"optional_sources": [source]}
        outputs = {"citations": []}
        self.assertTrue(cites_expected_pages(outputs, expected).value)
        self.assertEqual(_precision(outputs, expected, lambda c, s: True), 1.0)
        outputs["citations"] = [{"filename": "Report.pdf", "page_start": 1, "page_end": 1}]
        self.assertTrue(cites_expected_pages(outputs, expected).value)
        outputs["citations"][0]["page_start"] = 2
        outputs["citations"][0]["page_end"] = 2
        self.assertFalse(cites_expected_pages(outputs, expected).value)
        self.assertFalse(cites_expected_pages({"citations": []}, {"sources": [source]}).value)


class CatalogTests(unittest.TestCase):
    def test_named_spaces_resolve_existing_ids_and_create_only_missing_entries(self) -> None:
        created = []

        def reply(request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                return httpx.Response(
                    200,
                    json=[
                        {"id": "default", "name": "Default"},
                        {"id": "safety", "name": "WORKPLACE HEALTH AND SAFETY - GREAT BRITAIN"},
                    ],
                )
            created.append(json.loads(request.content)["name"])
            return httpx.Response(201, json={"id": "schools"})

        with httpx.Client(
            base_url="http://fixture", transport=httpx.MockTransport(reply)
        ) as client:
            with self.assertRaisesRegex(ValueError, "Knowledge space is missing"):
                resolve_spaces(client)
            self.assertEqual(created, [])
            self.assertEqual(
                resolve_spaces(client, create=True),
                {
                    "school-operations": "schools",
                    "workplace-safety": "safety",
                },
            )
        self.assertEqual(created, ["School operations - England"])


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
    def test_without_reindex_the_run_uploads_nothing_and_names_missing_documents(self) -> None:
        held = {"A": [{"id": "a", "filename": "A.pdf", "status": "processing"}], "B": []}
        manifest = {"documents": [{"path": "safety/A.pdf"}, {"path": "safety/B.pdf"}]}
        methods = []

        def answer(request: httpx.Request) -> httpx.Response:
            methods.append(request.method)
            return httpx.Response(200, json={"items": held[request.url.params["q"]]})

        with (
            httpx.Client(
                base_url="http://fixture", transport=httpx.MockTransport(answer)
            ) as client,
            patch("run.MANIFEST", manifest),
            patch("run.resolve_spaces", return_value={"safety": "space"}) as spaces,
            patch("run.wait_until_indexed") as wait,
            patch("builtins.print") as shown,
        ):
            index_documents(client, reindex=False)
        self.assertEqual(methods, ["GET", "GET"])
        spaces.assert_called_once_with(client, create=False)
        wait.assert_called_once_with(client, ["a"])
        shown.assert_called_once_with("Not in the app, so cases citing it can fail: safety/B.pdf")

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


class DatasetTests(unittest.TestCase):
    def test_named_cases_run_alone_and_carry_their_id(self) -> None:
        records = dataset(["warehouse-first-aiders"])
        self.assertEqual([r["expectations"]["case"] for r in records], ["warehouse-first-aiders"])
        self.assertEqual(len(dataset(None)), 10)

    def test_an_unknown_case_stops_the_run(self) -> None:
        with self.assertRaisesRegex(SystemExit, "no-such-case"):
            dataset(["warehouse-first-aiders", "no-such-case"])


class EvaluateTests(unittest.TestCase):
    def test_each_answer_traces_itself_so_mlflow_asks_no_trial_answer(self) -> None:
        seen: dict = {}

        def evaluate(data: list, predict_fn: object, scorers: list) -> SimpleNamespace:
            seen["skip"] = os.environ.get("MLFLOW_GENAI_EVAL_SKIP_TRACE_VALIDATION")
            seen["predict"] = predict_fn
            return SimpleNamespace(metrics={})

        env = {
            k: "x" for k in ("LITELLM_KEY_EVALUATION", "FIRST_ADMIN_EMAIL", "FIRST_ADMIN_PASSWORD")
        }
        with (
            patch.dict(os.environ),
            patch.object(sys, "argv", ["run.py", "--case", "warehouse-first-aiders"]),
            patch.object(run, "read_env", return_value=env),
            patch.object(run, "login"),
            patch.object(run, "index_documents", return_value={}),
            patch.object(run, "evaluation_user"),
            patch.object(run, "case_results", return_value=[]),
            patch.multiple(
                run.mlflow,
                set_tracking_uri=MagicMock(),
                set_experiment=MagicMock(),
                start_run=MagicMock(),
                log_params=MagicMock(),
                log_dict=MagicMock(),
            ),
            patch.object(run.mlflow.genai, "evaluate", evaluate),
            redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")),
        ):
            run.main()
            self.assertEqual(seen["skip"], "true")
            run.evaluation_user.return_value.post.return_value.json.return_value = {"id": "room"}
            question = {"space": "workplace-safety", "question": "Question?", "history": []}
            with patch.object(run, "ask", return_value={}), NoOpTracerPatcher() as counter:
                check_model_prediction(seen["predict"], question)
        self.assertEqual(counter.count, 1)


if __name__ == "__main__":
    unittest.main()
