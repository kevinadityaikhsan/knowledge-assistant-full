"""Offline checks for monitoring configuration publication in the pinned MLflow image."""

import json
import unittest
from functools import partial
from unittest.mock import patch

import monitoring


class PublicationTests(unittest.TestCase):
    def test_schedule_prerequisites_survive_interrupted_publication(self) -> None:
        keys = [
            monitoring.MLFLOW_ISSUE_DETECTION_SCHEDULE_TRACE_FILTER,
            monitoring.MLFLOW_ISSUE_DETECTION_PRIORITIES,
            monitoring.MLFLOW_ISSUE_DETECTION_SCHEDULE,
        ]

        def write(
            saved: dict, failure: int | None, experiment_id: str, key: str, value: str
        ) -> None:
            self.assertEqual(experiment_id, "experiment")
            self.assertEqual(key, keys[len(saved)])
            if failure == len(saved) + 1:
                raise RuntimeError("Store unavailable")
            saved[key] = value

        for failure in (None, 1, 2, 3):
            with self.subTest(failure=failure):
                saved = {}
                with patch.object(monitoring, "MlflowClient") as client:
                    client.return_value.set_experiment_tag.side_effect = partial(
                        write, saved, failure
                    )
                    if failure:
                        with self.assertRaisesRegex(RuntimeError, "Store unavailable"):
                            monitoring.schedule_detection("experiment")
                    else:
                        monitoring.schedule_detection("experiment")
                        self.assertEqual(json.loads(saved[keys[2]])["timezone"], "Asia/Jakarta")
                        self.assertIn("completed", saved[keys[0]])
                        priorities = json.loads(saved[keys[1]])
                        self.assertEqual(priorities, {"instructions": monitoring.PRIORITIES})
                if keys[2] in saved:
                    self.assertIn(keys[0], saved)
                    self.assertIn(keys[1], saved)


if __name__ == "__main__":
    unittest.main()
