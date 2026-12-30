"""The knowledge graph's closed lists: entity classes, the forces of a fact and ODRL's operators."""

from typing import Literal

# Upper classes any field shares, each a schema.org or gist class.
EntityClass = Literal[
    "person",
    "group",
    "organization",
    "place",
    "work",
    "artifact",
    "event",
    "activity",
    "concept",
]

# A rule's deontic force, after ODRL and LegalRuleML, with the constitutive and plain statement.
Force = Literal[
    "obligation",
    "prohibition",
    "permission",
    "recommendation",
    "definition",
    "statement",
]

# The ODRL operators a constraint compares its operand with its value by.
Operator = Literal["eq", "neq", "lt", "lteq", "gt", "gteq", "isA", "isPartOf", "isAnyOf"]
