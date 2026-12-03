"""The entity types and fact predicates of the knowledge graph."""

from typing import Literal

EntityType = Literal[
    "role",
    "department",
    "organization",
    "process",
    "policy",
    "form",
    "system",
    "document",
    "concept",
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
