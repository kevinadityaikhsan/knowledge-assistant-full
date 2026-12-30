"""The last stage of indexing: every item leads back to a run, and runs nothing rests on go."""

from collections.abc import Iterator

from bs4 import BeautifulSoup
from bson import ObjectId

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.mongo import activities, answers, decisions, documents
from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.lineage import forgotten

# Each item and the runs and answers it names, the runs it must name included as null when absent.
GRAPH_LINKS = """CALL () {
  MATCH (c:Chunk|InactiveChunk {document_id: $id})
  RETURN "passage " + c.id AS item,
         [c.activity, c.embedding_activity]
         + CASE WHEN c.kind = "rows" THEN [] ELSE [c.statements_activity] END
         + CASE WHEN c.extraction_answer IS NULL THEN [] ELSE [c.extraction_activity] END AS runs,
         [a IN [c.statements_answer, c.extraction_answer] WHERE a IS NOT NULL] AS answers
  UNION ALL
  MATCH (f:Fact|InactiveFact {document_id: $id})
  RETURN "fact " + f.id AS item, [f.activity] AS runs, [] AS answers
  UNION ALL
  MATCH (c:Chunk|InactiveChunk {document_id: $id})-[m:MENTIONS]->(e)
  RETURN "mention of " + e.id + " in passage " + c.id AS item, [m.activity] AS runs, [] AS answers
}
RETURN item, runs, answers"""

Link = tuple[str, list[str | None], list[str]]


def _required(document: dict) -> list[str]:
    """The run fields every indexed document of its format holds."""
    found = ["summary_activity", "questions_activity", "knowledge_activity"]
    if document["source_format"] in spreadsheets.FORMATS:
        return [*found, "tables_activity"]
    # A Word or PowerPoint file's PDF is made at upload, while a PDF upload is its own.
    converted = ["pdf_activity"] if document["source_format"] != "pdf" else []
    return [*found, "record_activity", *converted]


def _document_links(document: dict) -> Iterator[Link]:
    # A document holds `changes` from its upload, written only when a comparison ran.
    compared = ["changes_activity"] if document.get("changes") is not None else []
    fields = _required(document) + compared
    for field in fields:
        yield f"the document's {field}", [document.get(field)], []
    for field in ("summary_answer", "questions_answer", "changes_answer"):
        if document.get(field):
            yield f"the document's {field}", [], [document[field]]
    for table in document.get("tables_answers", []):
        yield f"worksheet {table['worksheet']}'s tables", [], [table["answer"]]


async def _page_links(document: dict) -> list[Link]:
    """Each page of the stored record with the answers its section names."""
    if document["source_format"] in spreadsheets.FORMATS:
        return []
    html = (await storage.get_file(str(document["_id"]), "html")).decode()
    found: list[Link] = []
    for section in BeautifulSoup(html, "html.parser").find_all("section", recursive=False):
        named = section.get("data-answers", "").split()
        item = f"page {section['data-page']}"
        if section.get_text(strip=True) and not named:
            raise RuntimeError(
                f"Lineage stops at {item}: its section names no answer it was read from."
            )
        found.append((item, [], named))
    return found


def _broken(links: list[Link], ran: set[str], held: dict[str, set[str]]) -> str | None:
    """The first break in the links, in words that name the item and the missing link."""
    for item, runs, rested in links:
        for run in runs:
            if run is None:
                return f"{item}, which names no run"
            if run not in ran:
                return f"{item}, whose run {run} is no run of the document"
        for answer in rested:
            if not held.get(answer, set()) & ran:
                return f"{item}, whose answer {answer} is kept for no run of the document"
    return None


async def _vectors(document: dict, ran: list[dict]) -> None:
    """Fails unless the document's vectors share one model with the space's other documents."""
    models = {model for run in ran for model in run.get("vectors", [])}
    if len(models) != 1:
        raise RuntimeError(f"Lineage stops at the vectors: their runs name {sorted(models)}.")
    others = await documents.distinct(
        "_id",
        {"space_id": document["space_id"], "status": "indexed", "_id": {"$ne": document["_id"]}},
    )
    theirs = await activities.distinct(
        "vectors", {"subject.document": {"$in": list(map(str, others))}}
    )
    if stray := set(theirs) - models:
        raise RuntimeError(
            f"Lineage stops at the vectors: {models.pop()} beside the space's {sorted(stray)}."
        )


async def check_lineage(document_id: ObjectId) -> set[str]:
    """The runs the document's items name, failing at the first item whose line stops short."""
    document = await documents.find_one({"_id": document_id})
    ran = await activities.find({"subject.document": str(document_id)}).to_list()
    ids = {run["_id"] for run in ran}
    links = [*_document_links(document), *await _page_links(document)]
    links += [
        (row["item"], row["runs"], row["answers"])
        for row in await rows(GRAPH_LINKS, id=str(document_id))
    ]
    named_runs = {run for _, runs, _ in links for run in runs if run}
    async for decision in decisions.find({"activity": {"$in": sorted(ids)}}):
        rested = [part["answer"] for part in decision["rests_on"]]
        links.append((f"decision {decision['_id']}", [decision["activity"]], rested))
    named = sorted({answer for _, _, rested in links for answer in rested})
    held = {
        found["_id"]: set(found["activities"])
        async for found in answers.find({"_id": {"$in": named}}, {"activities": 1})
    }
    if broken := _broken(links, ids, held):
        raise RuntimeError(f"Lineage stops at {broken}.")
    await _vectors(document, ran)
    return named_runs


async def released(document_id: ObjectId, named: set[str]) -> None:
    """Forgets the runs of earlier rounds that no item names, as nothing published rests on them."""
    document = await documents.find_one({"_id": document_id}, {"processing.round": 1})
    current = document["processing"]["round"]
    earlier = {"subject.document": str(document_id), "round": {"$lt": current}}
    ran = await activities.distinct("_id", earlier)
    # The latest attempt stays whole for its audit, and an earlier run an item names stays too.
    await forgotten([run for run in ran if run not in named])
