import re
from pathlib import Path

import knowledge_assistant
from knowledge_assistant.clients.neo4j import SCHEMA

QUERIED = re.compile(r"queryNodes\(\s*'(\w+)'|VECTOR INDEX (\w+) FOR")


def test_every_index_a_query_reads_is_one_the_schema_creates() -> None:
    created = set(re.findall(r"INDEX (\w+) IF NOT EXISTS", " ".join(SCHEMA)))
    source = Path(knowledge_assistant.__file__).parent
    queried = {
        (name or vector, path.relative_to(source).as_posix())
        for path in source.rglob("*.py")
        if path.name != "neo4j.py"
        for name, vector in QUERIED.findall(path.read_text(encoding="utf-8"))
    }
    assert queried
    assert {(name, where) for name, where in queried if name not in created} == set()
