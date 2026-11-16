"""Public source files and their named knowledge spaces."""

import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
MANIFEST = json.loads((ROOT / "corpus.json").read_text(encoding="utf-8"))


def source_path(document: dict) -> Path:
    path = (ROOT / "documents" / document["path"]).resolve()
    if not path.is_relative_to((ROOT / "documents").resolve()):
        raise ValueError("Corpus paths must stay inside documents.")
    return path


def resolve_spaces(client: httpx.Client, *, create: bool = False) -> dict[str, str]:
    response = client.get("/spaces")
    response.raise_for_status()
    existing = {entry["name"].casefold(): entry["id"] for entry in response.json()}
    resolved = {}
    for key, name in MANIFEST["spaces"].items():
        if name.casefold() not in existing:
            if not create:
                raise ValueError(f"Knowledge space is missing: {name}")
            response = client.post("/spaces", json={"name": name})
            response.raise_for_status()
            existing[name.casefold()] = response.json()["id"]
        resolved[key] = existing[name.casefold()]
    return resolved
