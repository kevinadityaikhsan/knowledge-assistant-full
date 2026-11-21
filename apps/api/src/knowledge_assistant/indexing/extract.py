"""Knowledge extraction per chunk: the entities a passage is about and the facts that connect them.

Every fact quotes its passage. Checks in code keep only what the passage shows: an entity's text
and a fact's quote must appear in the chunk, every number in a fact's value must appear in its
quote, and every number in its condition in the chunk. Entities of one document are grouped by an
identity key.
"""

import asyncio
import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel, Field

from knowledge_assistant.clients.llm import chat_model, gather_calls
from knowledge_assistant.settings import settings
from knowledge_assistant.usage.tracker import UsageTracker

EXTRACT_SYSTEM = """You turn one passage of a source document into knowledge-graph facts.
Document: {title}
About the document: {description}
Section: {section}

Entities are what the rules are about: roles, departments, processes, policies, forms, systems,
other documents, and concepts such as "Petty cash" or "Annual leave". An entity is a thing named
by a noun; a step or instruction, such as "Pick up your laptop", is a fact about the process or
thing it concerns.
- Name each entity in full, as the passage writes it, in the singular, keeping codes, for example
  "Expense Claim Form (EC-01)". Use one name per entity throughout.
- An amount, number, date, time, duration, colour code or ratio is never an entity; it is the value
  of a fact. This document itself is never an entity: for a rule about the whole document, the
  subject is what the document governs, for example "Business travel".
- `surface` is the entity's text exactly as the passage writes it. `aliases` are other names the
  passage gives it, such as an abbreviation or a translation.
- `description` says in one sentence what the passage says about the entity.

Facts are the passage's rules and statements. Each fact carries one whole rule: its value and
every condition the passage attaches to it, such as who, how much, when and by when.
- `subject` and `object` are entity names from your list; `object` is empty when the fact states a
  value.
- `predicate`: approves (a role or department approves something), requires (something needs a
  form, document, step or condition), responsible_for (a role or department does or owns
  something), applies_to (a rule covers someone or something), uses (something is done with a
  form, system or tool), part_of (something belongs to a larger whole), has_limit, has_deadline
  and has_value (the subject's limit, deadline or other value, given in `value`), defined_as (what
  a term means), related_to (any other link).
- `value` is the amount, limit, deadline, time or other value exactly as written; empty when the
  rule has none.
- `condition` is when the fact applies, such as a grade, a trip type or an amount range. In a
  table, each cell is one fact, and its row and column headers make the condition.
  A diagram path retains its parent category, branch condition and outcome together; never
  transfer a branch's treatment or value to a neighboring category.
- `statement` is one self-contained sentence.
- `quote` is copied character for character from the passage and shows the fact.
Extract every rule in the passage. Write descriptions and statements in the passage's language."""

EntityType = Literal[
    "role", "department", "process", "policy", "form", "system", "document", "concept"
]
Predicate = Literal[
    "approves",
    "requires",
    "responsible_for",
    "applies_to",
    "uses",
    "part_of",
    "has_limit",
    "has_deadline",
    "has_value",
    "defined_as",
    "related_to",
]
# Dense tables need a longer extraction timeout than interactive chat.
EXTRACT_TIMEOUT = 600
VALUE_PREDICATES = {"has_limit", "has_deadline", "has_value"}
ACTOR_PREDICATES = {"approves", "responsible_for"}
ACTORS = {"role", "department"}


class ExtractedEntity(BaseModel):
    name: str
    surface: str
    type: EntityType
    description: str
    aliases: list[str] = Field(default_factory=list)


class ExtractedFact(BaseModel):
    subject: str
    predicate: Predicate
    object: str | None
    value: str | None
    condition: str | None
    statement: str
    quote: str


class Extraction(BaseModel):
    entities: list[ExtractedEntity]
    facts: list[ExtractedFact]


SYMBOLS = str.maketrans(
    {
        "‐": "-",
        "‑": "-",
        "‒": "-",
        "–": "-",
        "—": "-",
        "−": "-",
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
    }
)
# Table pipes and Markdown emphasis, which the transcribed pages carry and quotes may leave out.
MARKUP = re.compile(r"[|*#`_>]")
CODE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*-\d[A-Za-z0-9]*\b")
NUMBER = re.compile(r"[+-]?\d[\d.,]*")
ARTICLES = {"the", "a", "an"}


def squash(text: str) -> str:
    """Text for comparison: Unicode-normalized, case-folded, without markup, single-spaced."""
    text = unicodedata.normalize("NFKC", text).translate(SYMBOLS)
    return " ".join(MARKUP.sub(" ", text).casefold().split())


def canonical(name: str) -> str:
    """A name without punctuation, articles, or the plural of its last word."""
    words = [w for w in re.sub(r"[^\w]+", " ", squash(name)).split() if w not in ARTICLES]
    if (
        words
        and len(words[-1]) > 3
        and words[-1][-1] == "s"
        and words[-1][-2:] not in {"ss", "us", "is"}
    ):
        words[-1] = words[-1][:-1]
    return " ".join(words)


def identity_key(name: str) -> str:
    """A form or document code when the name carries exactly one, otherwise the canonical name."""
    codes = {code.upper() for code in CODE.findall(name)}
    return f"code:{codes.pop()}" if len(codes) == 1 else canonical(name)


def identity_keys(names: list[str]) -> set[str]:
    """The identity keys of names; a name of only articles or punctuation has none."""
    return {key for name in names if (key := identity_key(name))}


def entity_id(space_id: str, key: str) -> str:
    return "ent_" + hashlib.sha1(f"{space_id}:{key}".encode()).hexdigest()[:16]


def numeric_tokens(text: str) -> set[str]:
    """Keep decimal and grouping separators; extracted numbers must use the source's format."""
    return {number.rstrip(".,") for number in NUMBER.findall(squash(text))}


def pick_name(names: list[str]) -> str:
    """The most frequent name, the longest on a tie."""
    counts = Counter(names)
    return max(counts, key=lambda name: (counts[name], len(name)))


async def extract(
    chunks: list[dict],
    context: dict,
    tracker: UsageTracker,
    progress: Callable[[int], Awaitable[None]],
) -> list[Extraction]:
    """One extraction per chunk; `context` holds the document's title and description."""
    model = chat_model("extract", timeout=EXTRACT_TIMEOUT).with_structured_output(
        Extraction, method="json_schema"
    )
    semaphore = asyncio.Semaphore(settings.llm_concurrency)

    async def one(chunk: dict) -> Extraction:
        if chunk.get("worksheet"):
            await progress(1)
            return Extraction(entities=[], facts=[])
        system = EXTRACT_SYSTEM.format(**context, section=chunk["section"] or "-")
        async with semaphore:
            result = await model.ainvoke(
                [("system", system), ("human", chunk["text"])], config={"callbacks": [tracker]}
            )
        await progress(1)
        return result

    return await gather_calls(one(chunk) for chunk in chunks)


def _mentions(
    chunk: dict, extraction: Extraction, title: str, text: str, rejected: Counter
) -> tuple[dict[str, dict], dict[str, str]]:
    """The chunk's entity mentions by identity key, and the key of every name they go by."""
    mentions: dict[str, dict] = {}
    names: dict[str, str] = {}
    own = canonical(title)
    for item in extraction.entities:
        key = identity_key(item.name)
        if canonical(item.name) == own:
            rejected["this_document"] += 1
            continue
        surface, name = squash(item.surface), squash(item.name)
        if not key or not any(candidate and candidate in text for candidate in (surface, name)):
            rejected["entity_not_in_text"] += 1
            continue
        mention = mentions.setdefault(
            key,
            {
                "key": key,
                "chunk_id": chunk["id"],
                "name": item.name.strip(),
                "surface": item.surface.strip()
                if surface and surface in text
                else item.name.strip(),
                "type": item.type,
                "description": item.description.strip(),
                "aliases": [],
            },
        )
        for alias in [item.name, item.surface, *item.aliases]:
            alias = alias.strip()
            if not canonical(alias):
                continue
            names[canonical(alias)] = key
            if alias != mention["name"] and alias not in mention["aliases"]:
                mention["aliases"].append(alias)
    return mentions, names


def _fact(
    item: ExtractedFact, chunk_id: str, text: str, mentions: dict[str, dict], names: dict[str, str]
) -> dict | str:
    """A fact the chunk shows, or the reason it is rejected."""
    subject = names.get(canonical(item.subject))
    target = names.get(canonical(item.object)) if item.object else None
    value = (item.value or "").strip()
    value = value if re.search(r"\w", value) else None
    condition = (item.condition or "").strip() or None
    predicate = item.predicate
    if subject is None or (item.object and target is None):
        return "unknown_entity"
    if target is None and predicate not in VALUE_PREDICATES:
        predicate = "has_value"
    if predicate in VALUE_PREDICATES and value is None:
        return "no_object_or_value"
    if predicate in ACTOR_PREDICATES and mentions[subject]["type"] not in ACTORS:
        predicate = "related_to"
    if not squash(item.quote) or squash(item.quote) not in text:
        return "quote_not_in_text"
    # A value comes from the quoted text; a condition may come from a table or section header.
    if not numeric_tokens(value or "") <= numeric_tokens(item.quote):
        return "number_not_in_quote"
    if not numeric_tokens(condition or "") <= numeric_tokens(text):
        return "number_not_in_text"
    return {
        "chunk_id": chunk_id,
        "subject": subject,
        "object": target,
        "predicate": predicate,
        "value": value,
        "condition": condition,
        "statement": item.statement.strip(),
        "quote": item.quote.strip(),
    }


def check(
    chunk: dict, extraction: Extraction, title: str
) -> tuple[list[dict], list[dict], Counter]:
    """The entity mentions and facts that the chunk shows, and the count of rejections by reason."""
    text = squash(chunk["text"])
    rejected: Counter = Counter()
    mentions, names = _mentions(chunk, extraction, title, text, rejected)
    facts: list[dict] = []
    seen: set[tuple] = set()
    for item in extraction.facts:
        fact = _fact(item, chunk["id"], text, mentions, names)
        if isinstance(fact, str):
            rejected[fact] += 1
            continue
        signature = tuple(fact[k] for k in ("subject", "predicate", "object", "value", "condition"))
        if signature not in seen:
            seen.add(signature)
            facts.append(fact)
    return list(mentions.values()), facts, rejected


def group(mentions: list[dict]) -> list[dict]:
    """A document's mentions grouped by identity key, each group with a name, type and aliases."""
    groups: dict[str, dict] = {}
    for mention in mentions:
        groups.setdefault(mention["key"], {"key": mention["key"], "mentions": []})[
            "mentions"
        ].append(mention)
    for item in groups.values():
        found = item["mentions"]
        item["name"] = pick_name([m["name"] for m in found])
        item["type"] = Counter(m["type"] for m in found).most_common(1)[0][0]
        aliases = {a for m in found for a in [m["name"], *m["aliases"]]} - {item["name"]}
        item["aliases"] = sorted(aliases)
        item["keys"] = sorted({item["key"], *identity_keys(list(aliases))})
    return list(groups.values())
