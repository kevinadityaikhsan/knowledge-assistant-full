"""Offline checkpoint checks against the pinned MLflow loader and processor."""

import re
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mlflow.genai.scorers.online.trace_checkpointer import (
    OnlineTraceScoringCheckpoint,
    OnlineTraceScoringTimeWindow,
)
from mlflow.genai.scorers.online.trace_loader import OnlineTraceLoader
from mlflow.genai.scorers.online.trace_processor import OnlineTraceScoringProcessor
from mlflow.tracing.constant import SpansLocation, TraceTagKey


class Store:
    def __init__(self, count: int, timestamp: int | None = None) -> None:
        self.infos = [
            SimpleNamespace(
                trace_id=f"t{number:06}",
                timestamp_ms=timestamp if timestamp is not None else number,
                intent="knowledge" if number % 2 else "catalog",
                tags={TraceTagKey.SPANS_LOCATION: SpansLocation.TRACKING_STORE.value},
            )
            for number in range(1, count + 1)
        ]
        self.loads: list[int] = []

    def batch_get_trace_infos(self, ids: list[str]) -> list:
        return [info for info in self.infos if info.trace_id in ids]

    def search_traces(
        self, filter_string: str, max_results: int, page_token: str | None, **kwargs: object
    ) -> tuple[list, str | None]:
        start = int(re.search(r"timestamp_ms >= (\d+)", filter_string)[1])
        end = int(re.search(r"timestamp_ms <= (\d+)", filter_string)[1])
        found = [info for info in self.infos if start <= info.timestamp_ms <= end]
        for intent in ("knowledge", "catalog"):
            if f"tags.intent = '{intent}'" in filter_string:
                found = [info for info in found if info.intent == intent]
        found.sort(key=lambda info: (info.timestamp_ms, info.trace_id))
        offset = int(page_token or 0)
        page = found[offset : offset + max_results]
        next_offset = offset + len(page)
        return page, str(next_offset) if next_offset < len(found) else None

    def batch_get_traces(self, ids: list[str]) -> list:
        self.loads.append(len(ids))
        return [SimpleNamespace(info=info) for info in self.infos if info.trace_id in ids]


class Checkpoints:
    def __init__(self, end: int) -> None:
        self.current: OnlineTraceScoringCheckpoint | None = None
        self.end = end

    def get_checkpoint(self) -> OnlineTraceScoringCheckpoint | None:
        return self.current

    def calculate_time_window(self) -> OnlineTraceScoringTimeWindow:
        return OnlineTraceScoringTimeWindow(
            self.current.timestamp_ms if self.current else 0, self.end
        )

    def persist_checkpoint(self, checkpoint: OnlineTraceScoringCheckpoint) -> None:
        self.current = checkpoint


class CheckpointTests(unittest.TestCase):
    def test_mixed_span_storage_routes_reads_and_preserves_input_order(self) -> None:
        infos = {
            name: SimpleNamespace(trace_id=name, tags=tags)
            for name, tags in (
                ("artifact", {}),
                ("sql", {TraceTagKey.SPANS_LOCATION: SpansLocation.TRACKING_STORE.value}),
                ("archive", {TraceTagKey.SPANS_LOCATION: SpansLocation.ARCHIVE_REPO.value}),
                ("incomplete", {TraceTagKey.SPANS_LOCATION: SpansLocation.TRACKING_STORE.value}),
            )
        }

        def load(ids: list[str]) -> list:
            self.assertEqual(ids, ["sql", "incomplete", "archive"])
            return [SimpleNamespace(info=infos[name]) for name in ("sql", "archive")]

        store = SimpleNamespace(
            batch_get_trace_infos=lambda ids: [infos[name] for name in ids if name in infos],
            batch_get_traces=load,
        )
        loader = OnlineTraceLoader(store)
        module = "mlflow.genai.scorers.online.trace_loader"
        repo = SimpleNamespace(download_trace_data=lambda: {"spans": []})
        with (
            patch(f"{module}.get_artifact_uri_for_trace", side_effect=lambda info: info.trace_id),
            patch(f"{module}.get_artifact_repository", return_value=repo) as repository,
        ):
            traces = loader.fetch_traces(["artifact", "sql", "incomplete", "archive", "missing"])
        self.assertEqual([trace.info.trace_id for trace in traces], ["artifact", "sql", "archive"])
        repository.assert_called_once_with("artifact")

    def processor(
        self,
        store: Store,
        groups: dict[str, list[str]],
        selected: set[int] | None = None,
        end: int = 2000,
    ) -> tuple[OnlineTraceScoringProcessor, Checkpoints, list[tuple[str, str]]]:
        scorers = {
            key: [SimpleNamespace(name=name) for name in names] for key, names in groups.items()
        }
        sampler = SimpleNamespace(
            group_scorers_by_filter=lambda **_: scorers,
            sample=lambda tid, choices: (
                choices if selected is None or int(tid[1:]) in selected else []
            ),
        )
        checkpoints = Checkpoints(end)
        processor = OnlineTraceScoringProcessor(
            OnlineTraceLoader(store), checkpoints, sampler, "experiment"
        )
        recorded: list[tuple[str, str]] = []

        def score(tasks: dict) -> None:
            for tid, task in tasks.items():
                self.assertIsNotNone(task.trace)
                recorded.extend((tid, scorer.name) for scorer in task.scorers)

        processor._execute_scoring = score
        return processor, checkpoints, recorded

    def drain(self, processor: OnlineTraceScoringProcessor, checkpoints: Checkpoints) -> None:
        for _ in range(8):
            processor.process_traces()
            if checkpoints.current == OnlineTraceScoringCheckpoint(checkpoints.end, None):
                processor.process_traces()
                return
        self.fail("Checkpoint did not reach the scanned window end")

    def test_sparse_filter_and_empty_sampled_prefix_keep_unread_traces(self) -> None:
        for selected in ({499, 501, 600, 601}, {601}):
            with self.subTest(selected=selected):
                store = Store(601)
                for info in store.infos:
                    info.intent = "knowledge" if info.trace_id == "t000601" else "catalog"
                processor, checkpoints, recorded = self.processor(
                    store,
                    {"": ["relevance"], "tags.intent = 'knowledge'": ["groundedness"]},
                    selected,
                )
                processor.process_traces()
                self.assertEqual(checkpoints.current, OnlineTraceScoringCheckpoint(500, "t000500"))
                self.drain(processor, checkpoints)
                expected = {(f"t{number:06}", "relevance") for number in selected}
                expected.add(("t000601", "groundedness"))
                self.assertEqual(set(recorded), expected)
                self.assertEqual(len(recorded), len(expected))

    def test_disjoint_filter_union_is_bounded_without_skipping(self) -> None:
        store = Store(1000)
        processor, checkpoints, recorded = self.processor(
            store,
            {"tags.intent = 'knowledge'": ["knowledge"], "tags.intent = 'catalog'": ["catalog"]},
        )
        self.drain(processor, checkpoints)
        self.assertEqual(len(recorded), 1000)
        self.assertEqual(len(set(recorded)), 1000)
        self.assertLessEqual(max(store.loads), 500)

    def test_timestamp_ties_progress_even_at_the_window_end(self) -> None:
        store = Store(1001, timestamp=1000)
        processor, checkpoints, recorded = self.processor(store, {"": ["all"]}, end=1000)
        self.drain(processor, checkpoints)
        self.assertEqual(len(recorded), 1001)
        self.assertEqual(len(set(recorded)), 1001)
        self.assertLessEqual(max(store.loads), 500)

    def test_exhausted_timestamp_is_not_scored_again_when_window_advances(self) -> None:
        store = Store(1, timestamp=1000)
        processor, checkpoints, recorded = self.processor(store, {"": ["all"]}, end=1000)
        self.drain(processor, checkpoints)
        checkpoints.end = 1001
        processor.process_traces()
        self.assertEqual(recorded, [("t000001", "all")])
        self.assertEqual(checkpoints.current, OnlineTraceScoringCheckpoint(1001, None))

    def test_empty_window_advances_and_failures_leave_the_checkpoint(self) -> None:
        processor, checkpoints, _ = self.processor(Store(0), {"": ["all"]})
        self.drain(processor, checkpoints)
        now = int(time.time() * 1000)
        for missing in (False, True):
            with self.subTest(missing=missing):
                # A recent trace whose spans are missing may still receive them.
                store = Store(1, timestamp=now)
                processor, checkpoints, _ = self.processor(store, {"": ["all"]}, end=now)
                target = processor._trace_loader if missing else processor
                name = "fetch_traces" if missing else "_execute_scoring"
                options = (
                    {"return_value": []} if missing else {"side_effect": RuntimeError("Failed")}
                )
                with patch.object(target, name, **options), self.assertRaises(RuntimeError):
                    processor.process_traces()
                self.assertIsNone(checkpoints.current)
                self.drain(processor, checkpoints)

    def test_a_trace_still_without_spans_after_the_grace_period_is_skipped(self) -> None:
        processor, checkpoints, recorded = self.processor(Store(2), {"": ["all"]})
        loader = processor._trace_loader
        complete = loader.fetch_traces

        def without_first(ids: list[str]) -> list:
            return [trace for trace in complete(ids) if trace.info.trace_id != "t000001"]

        with patch.object(loader, "fetch_traces", side_effect=without_first):
            self.drain(processor, checkpoints)
        self.assertEqual(recorded, [("t000002", "all")])


if __name__ == "__main__":
    unittest.main()
