"""How entity names become identity keys and entity IDs, so every mention of one entity meets."""

import hashlib
from collections import Counter

from knowledge_assistant.shared.text import folded


def identity_key(name: str) -> str:
    """A name in one form of its characters, case and spacing: all of identity that code decides."""
    return " ".join(folded(name).casefold().split())


def identity_keys(names: list[str]) -> set[str]:
    """The identity keys of names, of which one without a letter or digit has none."""
    return {key for name in names if any(map(str.isalnum, key := identity_key(name)))}


def entity_id(space_id: str, key: str) -> str:
    return "ent_" + hashlib.sha1(f"{space_id}:{key}".encode()).hexdigest()[:16]


def commonest(values: list[str | None]) -> str | None:
    """The value most of an entity's mentions give it, or None when none gives one."""
    found = Counter(value for value in values if value)
    return found.most_common(1)[0][0] if found else None


def pick_name(names: list[str]) -> str:
    """The most frequent name, the longest on a tie."""
    counts = Counter(names)
    return max(counts, key=lambda name: (counts[name], len(name)))


def names_of(mentions: list[dict]) -> tuple[str, list[str], list[str]]:
    """An entity's name, one other name for each other identity key its mentions give, and keys."""
    name = pick_name([m["name"] for m in mentions])
    written = {alias for m in mentions for alias in [m["name"], m.get("surface"), *m["aliases"]]}
    aliases: dict[str, str] = {}
    for alias in sorted(filter(None, written)):
        if identity_keys([alias]) and (key := identity_key(alias)) != identity_key(name):
            aliases.setdefault(key, alias)
    others = sorted(aliases.values())
    return name, others, sorted(identity_keys([name, *others]))
