"""The Postman collection and the API describe the same endpoints."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

from knowledge_assistant.main import create_app

COLLECTION = (
    Path(__file__).resolve().parents[3] / "postman" / "knowledge-assistant.postman_collection.json"
)
PREFIX = "/api/v1"


def requests(items: list[dict]) -> Iterator[dict]:
    for item in items:
        yield from requests(item["item"]) if "item" in item else [item]


def collection_endpoints() -> set[tuple[str, str]]:
    """Method and path of each API request, with variables and route parameters read as `{}`."""
    found = set()
    for item in requests(json.loads(COLLECTION.read_text(encoding="utf-8"))["item"]):
        url = item["request"]["url"]
        raw = url["raw"] if isinstance(url, dict) else url
        if raw.startswith("{{base_url}}"):
            path = raw.removeprefix("{{base_url}}").split("?")[0]
            found.add((item["request"]["method"], re.sub(r"\{\{\w+\}\}", "{}", path)))
    return found


def api_endpoints() -> set[tuple[str, str]]:
    """Method and path of each operation in the API's OpenAPI schema."""
    found = set()
    for path, operations in create_app().openapi()["paths"].items():
        if path.startswith(PREFIX):
            route = re.sub(r"\{\w+\}", "{}", path.removeprefix(PREFIX))
            found |= {(method.upper(), route) for method in operations}
    return found


def test_every_api_endpoint_has_a_postman_request() -> None:
    assert sorted(api_endpoints() - collection_endpoints()) == []


def test_every_postman_request_names_an_api_endpoint() -> None:
    assert sorted(collection_endpoints() - api_endpoints()) == []
