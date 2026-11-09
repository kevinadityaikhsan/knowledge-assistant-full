# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "neo4j==6.4.0", "httpx==0.28.1", "mlflow-skinny==3.18.0",
#     "python-docx==1.2.0", "python-pptx==1.0.2", "openpyxl==3.1.5", "fpdf2==2.8.9",
# ]
# ///
"""Offline graph structure checks with shared passages and non-sample documents."""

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
            kg_eval.load_graph(SimpleNamespace(run=run), [])

    def test_shared_passages_keep_grounding_and_whole_corpus_metrics(self) -> None:
        entities = [
            {
                "space": "finance",
                "id": "a",
                "name": "Grant",
                "type": "concept",
                "aliases": [],
                "documents": ["Sample.pdf", "Other.pdf"],
                "facts": 2,
                "mentions": [{"surface": "GRANT!", "chunk": "shared"}] * 50,
            },
            {
                "space": "finance",
                "id": "b",
                "name": "grant",
                "type": "concept",
                "aliases": [],
                "documents": ["Sample.pdf"],
                "facts": 0,
                "mentions": [{"surface": None, "chunk": "shared"}],
            },
            {
                "space": "hr",
                "id": "c",
                "name": "Absent policy",
                "type": "concept",
                "aliases": [],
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

        graph = kg_eval.load_graph(SimpleNamespace(run=run), ["Sample.pdf"])
        self.assertTrue(all("mentions" not in entity for entity in graph["entities"]))
        self.assertEqual([entity["grounded"] for entity in graph["entities"]], [True, True, False])
        result = kg_eval.structure(graph["entities"], {"finance": 2})
        self.assertEqual(result["finance_ungrounded_entities"], 0)
        self.assertEqual(result["finance_duplicate_names"], 1)
        self.assertEqual(result["finance_cross_document_entities"], 1)
        self.assertEqual(result["hr_ungrounded_entities"], 1)
        self.assertEqual(result["hr_entities"], 1)


if __name__ == "__main__":
    unittest.main()
