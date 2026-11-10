"""Normalize the Qdrant scroll tuple in the pinned dashboard read paths."""

from pathlib import Path


def main() -> None:
    old = "isinstance(results, list) and isinstance(results[0], list)"
    new = "isinstance(results, (list, tuple)) and isinstance(results[0], list)"
    for path in (Path("/opt/mem0server/main.py"), Path("/opt/mem0server/routers/entities.py")):
        text = path.read_text()
        if text.count(old) != 1:
            raise RuntimeError(f"Unexpected Mem0 read path: {path.name}")
        text = text.replace(old, new)
        if path.name == "main.py":
            start = text.index("POSTGRES_HOST = os.environ.get(")
            end = text.index("\napp = FastAPI(", start)
            text = text[:start] + text[end:]
            text = text.replace("    initialize_state,\n", "").replace(
                "    set_session_factory,\n", ""
            )
        path.write_text(text)


if __name__ == "__main__":
    main()
