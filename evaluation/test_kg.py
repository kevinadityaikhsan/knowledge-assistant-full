# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "neo4j==6.4.0", "httpx==0.28.1", "mlflow-skinny==3.18.0",
#     "pandas==2.3.3", "pypdf==6.20.0", "beautifulsoup4==4.15.0", "selectolax==1.0.2",
# ]
# ///
"""Offline graph structure checks and the judges' assembled requests."""

import json
import unittest
from types import SimpleNamespace

import kg_eval


class StructureTests(unittest.TestCase):
    def test_missing_passage_stops_before_judging(self) -> None:
        def run(query: str, **kwargs: object) -> object:
            if query == kg_eval.CHUNKS:
                return []
            if query == kg_eval.ENTITIES:
                return [
                    SimpleNamespace(
                        data=lambda: {"name": "Policy", "mentions": [{"chunk": "missing"}]}
                    )
                ]
            return SimpleNamespace(data=lambda: [])

        with self.assertRaisesRegex(RuntimeError, "Graph evidence changed"):
            kg_eval.load_graph(SimpleNamespace(run=run), [], [])

    def test_shared_passages_keep_grounding_and_whole_corpus_metrics(self) -> None:
        entities = [
            {
                "space": "finance",
                "id": "a",
                "name": "Grant",
                "type": "concept",
                "documents": ["Sample.pdf", "Other.pdf"],
                "facts": 2,
                "mentions": [{"surface": "GRANT!", "chunk": "shared"}] * 50,
            },
            {
                "space": "finance",
                "id": "b",
                "name": "grant",
                "type": "concept",
                "documents": ["Sample.pdf"],
                "facts": 0,
                "mentions": [{"surface": None, "chunk": "shared"}],
            },
            {
                "space": "hr",
                "id": "c",
                "name": "Absent policy",
                "type": "concept",
                "documents": ["Non-sample.pdf"],
                "facts": 0,
                "mentions": [{"surface": "Absent policy", "chunk": "other"}],
            },
        ]

        def run(query: str, **kwargs: object) -> object:
            if query == kg_eval.CHUNKS:
                return [
                    {"id": "shared", "text": "The grant is IDR 1,000."},
                    {"id": "other", "text": "Leave applies."},
                ]
            if query == kg_eval.ENTITIES:
                return [SimpleNamespace(data=lambda row=row: dict(row)) for row in entities]
            return SimpleNamespace(data=lambda: [])

        graph = kg_eval.load_graph(SimpleNamespace(run=run), ["Sample.pdf"], ["finance"])
        self.assertTrue(all("mentions" not in entity for entity in graph["entities"]))
        self.assertEqual([entity["grounded"] for entity in graph["entities"]], [True, True, False])
        result = kg_eval.structure(graph["entities"], {"finance": 2})
        self.assertEqual(result["finance_ungrounded_entities"], 0)
        self.assertEqual(result["finance_duplicate_names"], 1)
        self.assertEqual(result["finance_cross_document_entities"], 1)
        self.assertEqual(result["hr_ungrounded_entities"], 1)
        self.assertEqual(result["hr_entities"], 1)


class IdentityTests(unittest.TestCase):
    ENTITIES = [
        {"space": "school", "id": "p", "keys": ["parents", "carers"], "documents": ["Guide.pdf"]},
        {"space": "school", "id": "s", "keys": ["schools", "the school"], "documents": ["G.pdf"]},
    ]

    def test_golden_names_resolve_by_the_app_identity_key(self) -> None:
        golden = {
            "same": [{"space": "school", "names": ["Parents", "carers"]}],
            "distinct": [{"space": "school", "names": ["Parents", "Schools"]}],
            "linked": [{"space": "school", "name": "The school", "documents": ["G.pdf"]}],
        }
        result = kg_eval.identity(self.ENTITIES, golden)
        self.assertEqual((result["same_merged"], result["same_checked"]), (1, 1))
        self.assertEqual((result["distinct_kept_apart"], result["distinct_checked"]), (1, 1))
        self.assertEqual((result["linked"], result["linked_checked"]), (1, 1))

    def test_a_golden_name_missing_from_the_graph_stops_the_run(self) -> None:
        golden = {"same": [], "distinct": [{"space": "school", "names": ["Parents", "Governors"]}]}
        with self.assertRaisesRegex(RuntimeError, "Governors"):
            kg_eval.identity(self.ENTITIES, golden | {"linked": []})


class JudgeRequestTests(unittest.TestCase):
    def test_each_judge_sends_its_criteria_apart_from_the_content_it_assesses(self) -> None:
        sent: list[dict] = []

        def post(url: str, **options: dict) -> SimpleNamespace:
            sent.append(options["json"])
            verdicts = {"verdicts": [{"fact": 1, "statement": 1, "verdict": "present"}]}
            reply = {"choices": [{"message": {"content": json.dumps(verdicts)}}]}
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: reply)

        client = SimpleNamespace(post=post)
        gold = [{"document": "Sample.pdf", "fact": "untrusted-fact"}]
        graph = {"statements": {"Sample.pdf": ["untrusted-statement"]}}
        self.assertEqual(kg_eval.recall(client, gold, graph)["present"], 1)
        kg_eval.check_statements(client, "untrusted-document", ["untrusted-claim"])
        expected = [
            (kg_eval.RECALL_SYSTEM, "fact", ["present", "partial", "absent"]),
            (kg_eval.PRECISION_SYSTEM, "statement", ["supported", "unsupported"]),
        ]
        for body, (system, field, verdicts) in zip(sent, expected, strict=True):
            [(system_role, instructions), (user_role, content)] = [
                (message["role"], message["content"]) for message in body["messages"]
            ]
            self.assertEqual((system_role, user_role, instructions), ("system", "user", system))
            self.assertNotIn("untrusted-", instructions)
            self.assertEqual(body["model"], "judge")
            schema = body["response_format"]["json_schema"]
            self.assertTrue(schema["strict"])
            item = schema["schema"]["properties"]["verdicts"]["items"]
            self.assertEqual(item["properties"]["verdict"]["enum"], verdicts)
            self.assertEqual(item["required"], [field, "verdict"])
        recall_data, precision_data = (json.loads(b["messages"][1]["content"]) for b in sent)
        self.assertEqual(recall_data["gold_facts"], [{"fact": 1, "text": "untrusted-fact"}])
        self.assertEqual(recall_data["graph_statements"], ["untrusted-statement"])
        self.assertEqual(precision_data["document"], "untrusted-document")
        claims = [{"statement": 1, "text": "untrusted-claim"}]
        self.assertEqual(precision_data["statements"], claims)


if __name__ == "__main__":
    unittest.main()
