import json
import re
from collections import Counter
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bs4 import BeautifulSoup
from held import with_statements

from knowledge_assistant.aliases import ALIASES
from knowledge_assistant.clients.llm import REASKS, Refused
from knowledge_assistant.indexing import extract as extracting
from knowledge_assistant.indexing import pointing, resolve
from knowledge_assistant.indexing.chunking import chunk_pages
from knowledge_assistant.indexing.extract import (
    Constraint,
    ExtractedEntity,
    ExtractedFact,
    Extraction,
    Repair,
    Replacement,
    _distinct,
    group,
)
from knowledge_assistant.indexing.pointing import Stretch
from knowledge_assistant.indexing.resolve import _attached, _document_pairs, _join, root
from knowledge_assistant.knowledge.graph_store import entity_row
from knowledge_assistant.knowledge.identity import (
    entity_id,
    identity_key,
    identity_keys,
)
from knowledge_assistant.lineage import acting
from knowledge_assistant.shared.html import AROUND, blocks, printed, seen
from knowledge_assistant.shared.text import squash
from knowledge_assistant.usage.tracker import UsageTracker

CHUNK = {
    "id": "c1",
    "text": (
        "<h2>3. Expense claims and approval</h2><p>Claims are submitted with the Expense Claim "
        "Form (EC-01) within 14 calendar days after returning.</p><table><tr><th>Grade</th>"
        "<th>Domestic allowance (IDR/day)</th></tr>"
        "<tr><td>Manager</td><td>600,000</td></tr></table>"
    ),
}


@pytest.fixture(autouse=True)
def run() -> Iterator[None]:
    """Each test extracts in one indexing run, as the extract stage does."""
    with acting("extract-run"):
        yield


class Words(SimpleNamespace):
    """An extraction or one of its parts as the words the model means, before `pointed` here."""

    def model_copy(self, update: dict) -> "Words":
        return Words(**(vars(self) | update))


def entity(name: str, surface: str, type_: str, **fields: object) -> Words:
    """An entity as its words, which `check` here turns into its id and the stretches it means."""
    found = {"kind": None, "aliases": []} | fields
    return Words(name=name, surface=surface, type=type_, **found)


def _core(text: str) -> str:
    """The text without spaces and without the signs at either end of it."""
    return re.sub(r"^\W+|\W+$", "", "".join(text.split())).casefold()


def _anchored(found: pointing.Numbering, first: int, last: int) -> Stretch:
    """The stretch from word `first` to word `last`, named by the words printed at both ends."""

    def word(n: int) -> str:
        if not 0 <= n < len(found.at):
            return "-"
        key, at = found.at[n]
        return found.units[key].text[slice(*found.units[key].tokens[at])]

    return Stretch(first=first, first_word=word(first), last=last, last_word=word(last))


def _stretch(text: str, found: pointing.Numbering, allowed: list[str] | None = None) -> Stretch:
    """The printed words meant, exactly or else with signs printed against their edges."""
    wanted = "".join(printed(text).split()).casefold()
    for exact in (True, False) if wanted else ():
        for first, (key, n) in enumerate(found.at):
            if allowed is not None and key not in allowed:
                continue
            unit, held = found.units[key], ""
            for last in range(n, len(unit.tokens)):
                held += unit.text[slice(*unit.tokens[last])].casefold()
                if held == wanted or (
                    not exact and _core(held) == _core(wanted) and wanted in held
                ):
                    return _anchored(found, first, first + last - n)
                if len(held) > len(wanted) + 4:
                    break
    return _anchored(found, len(found.at), len(found.at))


def fact(subject: str, force: str, shows: str | list[str], **fields: object) -> Words:
    """A fact as its words: places, value and conditions, which `check` here turns into pointers."""
    found = {"action": "does", "object": None, "value": None, "based_on": None} | fields
    found = {"constraints": [], "names": [], "statement": "A statement."} | found
    places = [shows] if isinstance(shows, str) else shows
    return Words(subject=subject, force=force, places=places, **found)


def said(fact: dict) -> list[str]:
    return [quote["text"] for quote in fact["quotes"]]


def stated(chunk: dict) -> dict:
    """The chunk as indexing holds it: its text in blocks and its statements, one per sentence."""
    text = chunk["text"] if blocks(chunk["text"]) else f"<p>{chunk['text']}</p>"
    return with_statements([{**chunk, "text": text}])[0]


def _cells(piece: str) -> list[str]:
    """The printed text of each table cell a piece of evidence holds, or the whole piece."""
    found = BeautifulSoup(piece, "html.parser").find_all(["td", "th"])
    return [printed(str(cell)) for cell in found] or [printed(piece)]


def _ids(chunk: dict, words: list[str]) -> list[str]:
    """The shortest run of places holding each piece of a fact's evidence, or the piece itself."""
    held = list(pointing.places(chunk)[1].items())
    found: list[str] = []
    for part in (part for piece in words for part in _cells(piece) if part.strip()):
        runs = [
            [key for key, _ in held[start:end]]
            for start in range(len(held))
            for end in range(start + 1, len(held) + 1)
            if squash(part) in squash(" ".join(place.text for _, place in held[start:end]))
        ]
        found += min(runs, key=len) if runs else [part]
    return found


def about(description: str = "-") -> dict:
    """The document a passage stands in, as the model reads it beside the passage."""
    return {"title": "-", "description": description}


def pointed(chunk: dict, extraction: Words, context: dict | None = None) -> Extraction:
    """The extraction as the model points to what these words mean, entity ids being its names."""
    shown = pointing.places(chunk)[1]
    found = pointing.numbering(pointing.fields(context or about(), chunk), shown)
    # A name the model meant for an entity reaches it by the entity's name or surface.
    known = {
        identity_key(said): e.name
        for e in extraction.entities
        for said in (e.surface, e.name)
        if said and identity_key(said)
    }

    def ref(name: str | None) -> str | None:
        return known.get(identity_key(name), name) if name else None

    entities = [
        ExtractedEntity(
            id=e.name,
            name=e.name,
            surface=_stretch(e.surface, found),
            type=e.type,
            kind=_stretch(e.kind, found) if e.kind else None,
            aliases=[_stretch(alias, found) for alias in e.aliases],
        )
        for e in extraction.entities
    ]
    facts = []
    for f in extraction.facts:
        keys = _ids(chunk, f.places)
        rows = {row for key in keys if key in shown for row in shown[key].rows}
        near = {n for key in keys if key in shown for n in shown[key].near}
        beside = [key for key, place in shown.items() if place.rows & rows]
        allowed = [*keys, *beside, *near, "section"]
        values = [part for part in printed(f.value or "").split(";") if part.strip()]
        facts.append(
            ExtractedFact(
                subject=ref(f.subject),
                force=f.force,
                action=f.action,
                object=ref(f.object),
                value=[_stretch(part, found, keys) for part in values],
                constraints=[
                    Constraint(operator=c["operator"], value=_stretch(c["value"], found, allowed))
                    for c in f.constraints
                ],
                based_on=ref(f.based_on),
                names=[ref(name) for name in f.names],
                statement=f.statement,
                places=keys,
            )
        )
    return Extraction(entities=entities, facts=facts)


def check(chunk: dict, extraction: Words, description: str = "-") -> tuple:
    """The app's check with its faults counted by kind, each fact citing the places it names."""
    chunk = stated(chunk)
    context = about(description)
    mentions, facts, faults = extracting.check(chunk, pointed(chunk, extraction, context), context)
    return mentions, facts, Counter(fault.reason for fault in faults)


EXTRACTION = Words(
    entities=[
        entity("Expense claim", "Claims", "activity"),
        entity("Expense Claim Form (EC-01)", "Expense Claim Form (EC-01)", "work"),
        entity("Manager", "Manager", "group"),
        entity("Ghost", "Ghost entity", "concept"),
    ],
    facts=[
        fact(
            "Expense claim",
            "statement",
            "Claims are submitted with the Expense Claim Form (EC-01)",
            object="Expense Claim Form (EC-01)",
        ),
        fact(
            "Expense claim",
            "statement",
            "within 14 calendar days after returning",
            value="within 14 calendar days after returning",
        ),
        fact(
            "Manager",
            "statement",
            "<td>Manager</td><td>600,000</td>",
            value="600,000",
        ),
        fact("Manager", "statement", "<td>Manager</td><td>600,000", value="650,000 IDR/day"),
        fact("Manager", "obligation", "Claims are submitted", object="Expense claim"),
        fact("Expense claim", "obligation", "Claims are submitted", object="Manager"),
        fact("Ghost", "obligation", "Claims are submitted", object="Expense claim"),
        fact("Expense claim", "obligation", "Claims are paid weekly", object="Manager"),
        fact("Expense claim", "obligation", "Claims are submitted"),
        fact(
            "expense claim",
            "statement",
            "Claims are submitted with the Expense Claim Form (EC-01)",
            object="EC-01 form",
        ),
    ],
)


def test_an_identity_key_is_the_name_in_one_form_of_its_characters_case_and_spacing() -> None:
    assert identity_key("Laporan  Rugi–Laba") == identity_key("laporan rugi-laba")
    # PDF text often carries typographic or full-width dashes inside codes.
    for dash in "‐‑–−－":
        assert identity_key(f"Expense Claim Form (EC{dash}01)") == "expense claim form (ec-01)"
    # Words are never cut or dropped, as no rule can tell a plural from another word.
    for name, other in (("Securities", "Security"), ("Damages", "Damage"), ("Minutes", "Minute")):
        assert identity_key(name) != identity_key(other)
    assert identity_key("COVID-19 vaccine") != identity_key("COVID-19 symptoms")
    assert identity_key("form PC-01") != identity_key("form PC-02")
    assert entity_id("finance", "petty cash") != entity_id("hr", "petty cash")


def test_any_word_or_letter_tells_names_apart_and_only_the_judge_joins_them() -> None:
    lettered = ["Hepatitis A", "Category A waste", "The Regulations", "Fall from a height"]
    without = ["Hepatitis", "Category waste", "Regulations", "Fall from height"]
    for name, other in zip(lettered, without, strict=True):
        assert identity_key(name) != identity_key(other)
    assert identity_key("THE EMPLOYER") == identity_key("the  employer")
    assert identity_keys(["-", "(…)", "Manager"]) == {"manager"}


def test_check_keeps_what_the_chunk_shows() -> None:
    mentions, facts, rejected = check(CHUNK, EXTRACTION)

    assert sorted(m["name"] for m in mentions) == [
        "Expense Claim Form (EC-01)",
        "Expense claim",
        "Manager",
    ]
    assert dict(rejected) == {
        "entity_not_in_text": 1,
        "value_not_in_place": 1,
        "unknown_entity": 2,
        "place_not_in_passage": 1,
    }
    found = {(f["subject"], f["force"], f["object"], f["value"]) for f in facts}
    assert found == {
        ("expense claim", "statement", "expense claim form (ec-01)", None),
        ("expense claim", "statement", None, "within 14 calendar days after returning."),
        ("manager", "statement", None, "600,000"),
        ("manager", "obligation", "expense claim", None),
        ("expense claim", "obligation", "manager", None),
        ("expense claim", "obligation", None, None),
    }


def test_a_definition_without_a_second_entity_stays_a_definition() -> None:
    chunk = {"id": "c1", "text": "An accident is an unintended incident that causes injury."}
    accident = entity("Accident", "accident", "concept")
    meaning = "an unintended incident that causes injury"
    stated = Words(
        entities=[accident], facts=[fact("Accident", "definition", chunk["text"], value=meaning)]
    )
    [kept] = check(chunk, stated)[1]
    # A value holds the signs printed against its last word, as a page prints them.
    assert (kept["force"], kept["value"]) == ("definition", f"{meaning}.")


def test_a_duty_keeps_its_force_whatever_class_its_holder_is_given() -> None:
    chunk = {"id": "c1", "text": "Staff report spillages."}
    extraction = Words(
        entities=[entity("Staff", "Staff", "concept"), entity("Spillage", "spillages", "concept")],
        facts=[fact("Staff", "obligation", chunk["text"], object="Spillage")],
    )
    assert check(chunk, extraction)[1][0]["force"] == "obligation"


def test_mentions_group_by_identity_key_with_one_other_name_for_each_other_key() -> None:
    def mention(name: str, type_: str, aliases: list[str]) -> dict:
        return {"key": identity_key(name), "name": name, "surface": name, "kind": None} | {
            "type": type_,
            "aliases": aliases,
        }

    mentions = [
        mention("Director", "group", ["Dir."]),
        mention("Director", "group", []),
        mention("DIRECTOR", "person", ["dir.", "Dir."]),
        mention("Directors", "group", []),
    ]
    groups = {g["key"]: g for g in group(mentions)}

    # The name's other spellings key alike and so are no other name, nor are another key's twice.
    assert groups["director"] | {"mentions": None} == {
        "key": "director",
        "mentions": None,
        "name": "Director",
        "aliases": ["Dir."],
        "keys": ["dir.", "director"],
        "type": "group",
        "kind": None,
    }
    # A plural keys apart, as whether it names the same is the identity judge's question.
    assert groups["directors"]["keys"] == ["directors"]


def test_near_names_of_any_class_or_number_go_to_the_judge() -> None:
    def item(name: str, type_: str, vector: list[float]) -> dict:
        return {"key": name.casefold(), "name": name, "type": type_, "embedding": vector}

    hr = item("HR", "organization", [1.0, 0.0])
    human = item("Human resource", "organization", [0.96, 0.28])
    desk = item("IT desk", "organization", [0.0, 1.0])
    portal = item("HR portal", "artifact", [1.0, 0.0])
    pc01 = item("Form PC-01", "work", [0.0, 1.0])
    pc02 = item("Form PC-02", "work", [0.0, 1.0])
    groups = [hr, human, desk, portal, pc01, pc02]
    parent = {g["key"]: g["key"] for g in groups}

    found = {tuple(sorted((a["key"], b["key"]))) for a, b in _document_pairs(groups, parent)}
    # The judge sees the classes and the codes, so neither keeps a close pair from it.
    assert {("hr", "human resource"), ("hr", "hr portal"), ("form pc-01", "form pc-02")} <= found
    assert ("hr", "it desk") not in found

    # A shared name is worth a judgment even where the names are far apart.
    desk |= {"keys": ["it desk", "hr"]}
    assert [b["key"] for _, b in _document_pairs([hr | {"keys": ["hr"]}, desk], parent)] == [
        "it desk"
    ]

    # One thing can be given two classes, and the judge tells codes that differ apart.
    survey = item("Labour Force Survey", "activity", [1.0, 0.0]) | {"keys": ["lfs"]}
    lfs = item("LFS", "concept", [0.0, 1.0]) | {"keys": ["lfs"]}
    second = item("LFS-2", "concept", [0.0, 1.0]) | {"keys": ["lfs"]}
    third = item("LFS-3", "activity", [0.0, 1.0]) | {"keys": ["lfs"]}
    named = {g["key"]: g["key"] for g in (survey, lfs, second, third)}
    assert _document_pairs([survey, lfs], named) == [(survey, lfs)]
    assert _document_pairs([second, third], named) == [(second, third)]

    existing: dict[str, str] = {}
    _join(parent, existing, hr, human)
    _join(parent, existing, human, {"id": "ent_known", "existing": True})
    assert root(parent, "human resource") == root(parent, "hr") == "hr"
    assert existing == {"hr": "ent_known"}
    found = {tuple(sorted((a["key"], b["key"]))) for a, b in _document_pairs(groups, parent)}
    assert ("hr", "human resource") not in found


def test_an_entity_is_derived_from_its_mentions() -> None:
    record = {
        "id": "ent_1",
        "documents": ["d1", "d2"],
        "mentions": [
            {"name": "HR portal", "surface": "HR portal", "aliases": [], "type": "artifact"},
            {"name": "portal HR", "surface": "portal HR", "aliases": ["HR"], "type": "artifact"},
            {"name": "HR portal", "surface": "the HR portal", "aliases": [], "type": "concept"},
        ],
    }
    row = entity_row(record)

    assert row["name"] == "HR portal" and row["type"] == "artifact"
    assert row["aliases"] == ["HR", "portal HR", "the HR portal"]
    assert row["keys"] == ["hr", "hr portal", "portal hr", "the hr portal"]
    assert row["documents"] == ["d1", "d2"]
    assert entity_row({"id": "ent_2", "documents": [], "mentions": []}) is None


def test_an_alias_of_marks_alone_gives_no_identity_key() -> None:
    # The title the model reads before the passage prints a dash alone.
    manager = entity("Manager", "Manager", "group", aliases=["-"])
    rate = fact("Manager", "statement", "<td>Manager</td><td>600,000</td>", value="600,000")
    mentions, _, _ = check(CHUNK, Words(entities=[manager], facts=[rate]))
    assert mentions[0]["aliases"] == []
    assert group(mentions)[0]["keys"] == ["manager"]
    record = {
        "id": "ent_1",
        "documents": ["d1"],
        "mentions": [{"name": "Manager", "surface": "Manager", "aliases": ["--"], "type": "group"}],
    }
    row = entity_row(record)
    assert row["aliases"] == [] and row["keys"] == ["manager"]


def test_empty_names_and_surfaces_do_not_invent_entities() -> None:
    extraction = Words(
        entities=[
            entity("Ghost", "", "concept"),
            entity("", "Manager", "group"),
            entity("Manager", "", "group"),
        ],
        facts=[fact("Manager", "statement", "<td>Manager</td><td>600,000</td>", value="600,000")],
    )
    mentions, _, rejected = check(CHUNK, extraction)
    # An entity the passage names stands on the words it points to, never on its name alone.
    assert mentions == [] and rejected == {
        "entity_not_in_text": 2,
        "entity_unnamed": 1,
        "unknown_entity": 1,
    }


@pytest.mark.parametrize("quote", ["", "   ", "<b> </b><td></td>"])
def test_empty_normalized_quotes_are_rejected(quote: str) -> None:
    extraction = Words(
        entities=[entity("Manager", "Manager", "group")],
        facts=[fact("Manager", "statement", quote, value="Unlimited paid leave")],
    )
    _, facts, rejected = check(CHUNK, extraction)
    assert facts == []
    assert rejected["place_not_in_passage"] == 1


@pytest.mark.parametrize(
    ("source", "value"),
    [
        ("1.5", "1.5"),
        ("1,500", "1,500"),
        ("1.500,25", "1.500,25"),
        ("-15", "-15"),
        ("−15", "−15"),
        ("2025/26.¹ The", "2025/26.¹"),
        ("1996/97–2013", "1996/97–2013"),
        ("early-2020", "early-2020"),
    ],
)
def test_a_value_is_its_printed_words_with_every_sign_against_them(source: str, value: str) -> None:
    chunk = {"id": "rate", "text": f"The Manager rate is {source} USD per kilometre."}
    extraction = Words(
        entities=[entity("Manager", "Manager", "group")],
        facts=[fact("Manager", "statement", chunk["text"], value=value)],
    )
    _, facts, rejected = check(chunk, extraction)
    assert [item["value"] for item in facts] == [value] and not rejected


@pytest.mark.parametrize(
    ("quote", "value", "kept"),
    [
        ("Take 5 mg a day.", "5 mg", True),
        ("Take 5mg a day.", "5mg", True),
        ("Keep it above -5 °C.", "-5 °C.", True),
        ("Take 5–10 mg a day.", "5–10 mg", True),
        ("Stop at > 3 x ULN.", "> 3 x ULN.", True),
        ("Stop at > 3 x ULN.", "3 x ULN.", False),
        ("Store it at ± 2 °C.", "2 °C.", False),
        ("Stop at ≤ 3 x ULN.", "3 x ULN.", False),
        # A dash apart from a number may end a range or a list, which only the model can tell.
        ("Take 10 - 20 mg a day.", "20 mg", True),
        ("Total = 5 mg.", "5 mg.", True),
        ("The rate (4.7%) fell.", "(4.7%)", True),
        ("Take:\n- 5 mg a day", "5 mg", True),
        ("Hold below 50 x 10⁹/L.", "50 x 10⁹/L.", True),
    ],
)
def test_a_value_keeps_a_sign_its_page_prints_apart_before_it(
    quote: str, value: str, kept: bool
) -> None:
    extraction = Words(
        entities=[entity("Dose", "Dose", "concept")],
        facts=[fact("Dose", "statement", quote, value=value)],
    )
    _, facts, rejected = check({"id": "c1", "text": f"Dose. {quote}"}, extraction)
    assert [item["value"] for item in facts] == ([value] if kept else [])
    assert rejected == ({} if kept else {"value_unsigned": 1})


@pytest.mark.parametrize("value", ["<400", "1,250", "35", "-2.5", "(0.4)"])
def test_a_cells_value_is_its_printed_number_with_its_titles_beside_it(value: str) -> None:
    row = "".join(
        f"<td>{cell}</td>" for cell in ("Ibuprofen", "&lt;400", "1,250", "35", "-2.5", "(0.4)")
    )
    titles = ("Medicine", "Dose (mg)", "Cost", "Rate per 100,000", "Change (%)", "Result")
    text = (
        "<p>Take up to 5 g a day.</p><h2>Budget 2026 (USD million)</h2><table>"
        "<caption>Table 2: Medicines</caption>"
        f"<tr>{''.join(f'<th>{title}</th>' for title in titles)}</tr><tr>{row}</tr></table>"
    )
    extraction = Words(
        entities=[entity("Ibuprofen", "Ibuprofen", "concept")],
        facts=[fact("Ibuprofen", "statement", row, value=value)],
    )
    [kept] = check({"id": "c1", "text": text}, extraction)[1]
    # A unit or a scale the titles print goes with the value, as the fact holds its titles.
    assert kept["value"] == value and {"Dose (mg)", "Rate per 100,000"} <= set(kept["titles"])


def test_a_fact_shows_the_signs_of_its_page_without_the_marks_beside_them() -> None:
    text = (
        "<p>&gt; ULN: repeat the test.</p><table><tr><th>Test</th><th>Result</th></tr>"
        "<tr><td>|Z| score</td><td>|Z| &lt; 2</td></tr></table>"
    )
    copied = "|Z| score"
    extraction = Words(
        entities=[entity(copied, copied, "concept")],
        facts=[
            fact(copied, "statement", "<td>|Z| score</td><td>|Z| &lt; 2</td>", value="|Z| &lt; 2"),
            fact(
                copied,
                "statement",
                "&gt; ULN: repeat",
                constraints=[{"operator": "gt", "value": "&gt; ULN"}],
            ),
        ],
    )
    extraction.facts[0].statement = "A score of |Z| &lt; 2 is normal."
    (mention,), facts, rejected = check({"id": "c1", "text": text}, extraction)
    assert not rejected
    assert (mention["name"], mention["surface"]) == ("|Z| score", "|Z| score")
    assert [(f["value"], f["constraints"], said(f)) for f in facts] == [
        ("|Z| < 2", [], ["|Z| score", "|Z| < 2"]),
        (
            None,
            [{"operand": "", "operator": "gt", "value": "> ULN:"}],
            ["> ULN:", "repeat the test."],
        ),
    ]
    assert facts[0]["statement"] == "A score of |Z| < 2 is normal."


def test_a_cells_value_carries_the_unit_its_title_prints_as_a_title() -> None:
    text = (
        "<table><tr><th>Medicine</th><th>Dose (mg)</th></tr>"
        "<tr><td>Ibuprofen</td><td>&lt;400</td></tr></table>"
    )
    extraction = Words(
        entities=[entity("Ibuprofen", "Ibuprofen", "concept")],
        facts=[fact("Ibuprofen", "statement", "Ibuprofen <400", value="<400")],
    )
    [kept] = check({"id": "c1", "text": text}, extraction)[1]
    assert (kept["value"], kept["titles"]) == ("<400", ["Medicine", "Dose (mg)"])


def test_a_table_that_goes_on_untitled_gives_its_values_the_titles_of_the_page_before() -> None:
    first = (
        "<table><tr><th>Medicine</th><th>Dose (mg)</th></tr>"
        "<tr><td>Aspirin</td><td>75</td></tr></table>"
    )
    rows = "<tr><td>Codeine</td><td>30</td></tr><tr><td>Ibuprofen</td><td>400</td></tr>"
    doses = {"Codeine": "30", "Ibuprofen": "400"}
    extraction = Words(
        entities=[entity(name, name, "concept") for name in doses],
        facts=[
            fact(name, "statement", f"<td>{name}</td><td>{dose}</td>", value=dose)
            for name, dose in doses.items()
        ],
    )
    # The table goes on untitled, so its rows stand under the titles of the page before.
    found = [
        (item["value"], item["titles"])
        for n, passage in enumerate(chunk_pages([first, f"<table>{rows}</table>"], {0: "table"}))
        for item in check(passage | {"id": f"c{n}"}, extraction)[1]
    ]
    titles = ["Medicine", "Dose (mg)"]
    assert found == [("30", titles), ("400", titles)]


def test_a_value_stands_in_the_lead_in_its_fact_cites_with_its_item() -> None:
    page = {
        "id": "c1",
        "text": "<p>Reported at once within 3 days:</p><ul><li>deaths</li><li>fires</li></ul>",
    }
    lead_in = ["Reported at once within 3 days:", "deaths"]
    facts = [fact("Accident", "statement", lead_in, value=v) for v in ("At once", "in writing")]
    facts.append(fact("Accident", "statement", "deaths", value="At once"))
    extraction = Words(entities=[entity("Accident", "deaths", "concept")], facts=facts)
    _, kept, rejected = check(page, extraction)
    assert [item["value"] for item in kept] == ["at once"]
    assert rejected == {"value_not_in_place": 2}


@pytest.mark.parametrize(
    ("sentence", "kept"),
    [
        ("Hold it below 50 x 10⁹/L.", True),
        ("Hold it below 50 x 10⁶/L.", False),
        ("Hold it below 50 x 109/L.", False),
        ("Lead stays below 5 mg/m³.", True),
        ("Hold it for 1 day.", False),
    ],
)
def test_a_raised_number_is_a_number_of_its_own(sentence: str, kept: bool) -> None:
    page = {"id": "c1", "text": "Dose: hold below 50 x 10⁹/L.¹ Lead stays below 5 mg/m3."}
    limit = fact("Dose", "statement", "hold below 50 x 10⁹/L")
    extraction = Words(
        entities=[entity("Dose", "Dose", "concept")],
        facts=[limit.model_copy(update={"statement": sentence})],
    )
    assert bool(check(page, extraction)[1]) == kept


def test_a_condition_stands_in_its_place_with_the_mark_printed_against_it() -> None:
    chunk = {"id": "c1", "text": "126 workers were killed in 2025/26.² Accidents fell.³"}
    killed = fact("Worker", "statement", "126 workers were killed", value="126")
    facts = [
        killed.model_copy(update={"constraints": [{"operator": "eq", "value": year}]})
        for year in ("2025/26.²", "2024/25")
    ]
    extraction = Words(entities=[entity("Worker", "workers", "group")], facts=facts)
    _, kept, rejected = check(chunk, extraction)
    assert [item["constraints"][0]["value"] for item in kept] == ["2025/26.²"]
    assert rejected == {"constraint_not_in_place": 1}


def test_a_condition_is_about_the_title_over_its_cell_and_stands_there_or_in_what_names_it():
    text = (
        "<h2>First-aiders needed at all times</h2><table><tr><th>Employees</th>"
        "<th>First-aiders</th></tr><tr><td>More than 50</td><td>One</td></tr></table>"
    )
    held = [
        {"operator": "gt", "value": "50"},
        {"operator": "eq", "value": "at all times"},
        {"operator": "eq", "value": "on night shifts"},
    ]
    facts = [
        fact("First-aider", "obligation", ["More than 50", "One"], constraints=[c]) for c in held
    ]
    extraction = Words(entities=[entity("First-aider", "First-aiders", "group")], facts=facts)
    _, kept, rejected = check({"id": "c1", "text": text}, extraction)
    assert [item["constraints"] for item in kept] == [
        [{"operand": "Employees", "operator": "gt", "value": "50"}],
        [{"operand": "", "operator": "eq", "value": "at all times"}],
    ]
    assert rejected == {"constraint_not_in_place": 1}


@pytest.mark.parametrize(
    ("statement", "reason"),
    [
        ("Claims of up to 600,000 IDR a day are submitted within 14 days.", None),
        ("Trips of 3 days or more are claimed within 14 days.", None),
        ("Claims are submitted within 40 days of returning.", "number_not_in_text"),
        ("", "no_statement"),
        (" � ", "no_statement"),
        ("R&D claims are submitted within 14 days.", None),
        ("Claims <SUB and above are submitted within 14 days.", "markup_beyond_line"),
        ("Claims are <p>submitted</p> within 14 days.", "markup_beyond_line"),
    ],
)
def test_a_sentence_says_something_and_no_number_that_its_passages_lack(
    statement: str, reason: str | None
) -> None:
    quote = "within 14 calendar days after returning"
    deadline = fact("Expense claim", "statement", quote, value="14 calendar days")
    extraction = Words(
        entities=[entity("Expense claim", "Claims", "activity")],
        facts=[deadline.model_copy(update={"statement": statement})],
    )
    _, facts, rejected = check(CHUNK, extraction, "A trip takes 3 days or more.")
    assert [item["statement"] for item in facts] == ([] if reason else [statement])
    assert rejected == ({reason: 1} if reason else {})


@pytest.mark.parametrize(
    ("statement", "reason"),
    [
        ("24 Hour Gym trains staff within 10 days.", None),
        ("Under ISO 45001 staff are trained within 10 days.", None),
        ("Schedule 3 asks for training within 10 days.", None),
        ("The First-Aid Regulations 1981 ask for training within 10 days.", None),
        ("The Fire Order 2005 asks for training within 10 days.", "number_not_in_text"),
        ("Staff are trained within 10 days, as every one of 800 sites is.", None),
    ],
    ids=[
        "description",
        "title",
        "section",
        "a finished name",
        "an invented year",
        "a cut sentence",
    ],
)
def test_a_sentence_takes_a_number_from_what_names_its_subject_or_finishes_a_name(
    statement: str, reason: str | None
) -> None:
    quote = "We train staff within 10 days."
    text = f"{quote} This follows the Fire Order and the First-Aid Regulations"
    gym = entity("24 Hour Gym", "24 Hour Gym", "organization")
    named = [
        ("First-Aid Regulations 1981", "First-Aid Regulations"),
        ("Fire Order 2005", "Fire Order"),
    ]
    trained = fact("24 Hour Gym", "statement", quote, value="10 days")
    extraction = Words(
        entities=[gym, *(entity(name, surface, "work") for name, surface in named)],
        facts=[trained.model_copy(update={"statement": statement})],
    )
    # The next page finishes the sentence, so the passage holds it whole.
    pages = [f"<p>{text}</p>", "<p>1981, which bind every one of our 800 sites.</p>"]
    _, facts, rejected = check(
        _joined(*pages) | {"section": "Schedule 3"},
        extraction,
        "ISO 45001 system manual. The policy of 24 Hour Gym.",
    )
    assert [item["statement"] for item in facts] == ([] if reason else [statement])
    assert rejected == ({reason: 1} if reason else {})


def test_a_fact_citing_a_place_its_passage_lacks_is_rejected() -> None:
    chunk = stated({"id": "c1", "text": "<p>Visitors sign in.</p>"})
    visitor = entity("Visitor", "Visitors", "group")
    cited = [fact("Visitor", "obligation", places) for places in (["s1"], ["s1", "s9"], [])]
    extraction = Words(entities=[visitor], facts=cited)
    faults = extracting.check(chunk, pointed(chunk, extraction), about())[2]
    assert Counter(fault.reason for fault in faults) == {"place_not_in_passage": 2}


def test_a_table_fact_is_shown_with_its_cells_titles_and_the_words_around_each_quote() -> None:
    extraction = Words(
        entities=[entity("Manager", "Manager", "group")],
        facts=[fact("Manager", "statement", "<td>Manager</td><td>600,000</td>", value="600,000")],
    )
    [kept] = check(CHUNK, extraction)[1]
    assert kept["titles"] == ["Grade", "Domestic allowance (IDR/day)"]
    titles = "Grade Domestic allowance (IDR/day)"
    assert kept["quotes"] == [
        {
            "text": "Manager",
            "before": titles[-AROUND:],
            "after": "600,000",
            "unconfirmed": False,
            "page": None,
        },
        {
            "text": "600,000",
            "before": f"{titles} Manager"[-AROUND:],
            "after": "",
            "unconfirmed": False,
            "page": None,
        },
    ]


def test_a_fact_says_which_of_its_quotes_nothing_confirms() -> None:
    extraction = Words(
        entities=[entity("Manager", "Manager", "group")],
        facts=[fact("Manager", "statement", "<td>Manager</td><td>600,000</td>", value="600,000")],
    )
    # The table's second row, the manager's, is block 3 after the heading, paragraph and title row.
    [kept] = check({**CHUNK, "unconfirmed": [3]}, extraction)[1]
    assert [quote["unconfirmed"] for quote in kept["quotes"]] == [True, True]


def test_a_table_fact_is_shown_with_its_values_titles_however_many_of_them_it_cites() -> None:
    text = (
        '<table><thead><tr><th scope="col">Industry section</th>'
        '<th scope="col">Work-related ill health</th></tr></thead><tbody><tr>'
        '<th scope="row">Construction (SIC F)</th><td>No significant difference</td></tr>'
        "</tbody></table>"
    )
    industry = entity("Construction (SIC F)", "Construction (SIC F)", "organization")
    shows = ["Work-related ill health", "Construction (SIC F)", "No significant difference"]
    cited = fact("Construction (SIC F)", "statement", shows, value="No significant difference")
    [kept] = check({"id": "c1", "text": text}, Words(entities=[industry], facts=[cited]))[1]
    assert kept["titles"] == ["Construction (SIC F)", "Work-related ill health"]


def test_a_fact_cites_a_lead_in_and_its_item_as_its_places() -> None:
    text = "<p>The minimum provision is:</p><ul><li>a stocked first-aid kit;</li></ul>"
    extraction = Words(
        entities=[entity("First-aid provision", "provision", "concept")],
        facts=[
            fact("First-aid provision", "obligation", "is:</p>\n<ul>\n<li>a stocked first-aid kit;")
        ],
    )
    assert len(check({"id": "c1", "text": text}, extraction)[1]) == 1


def test_a_quote_may_leave_out_the_line_breaks_of_its_table_cell() -> None:
    chunk = {
        "id": "c1",
        "text": (
            "<table><tr><td>Manager</td><td>Holds<br> team meetings<br/>weekly</td></tr></table>"
        ),
    }
    extraction = Words(
        entities=[entity("Manager", "Manager", "group")],
        facts=[fact("Manager", "obligation", "Holds team meetings weekly")],
    )
    assert len(check(chunk, extraction)[1]) == 1


def test_names_with_entities_of_their_own_stay_apart() -> None:
    parent = {"parent": "parent", "carer": "carer"}
    existing = {"parent": "ent_parent", "carer": "ent_carer"}
    _join(parent, existing, {"key": "parent"}, {"key": "carer"})
    assert root(parent, "carer") == "carer"


def test_the_party_a_document_addresses_is_pointed_to_where_its_context_names_it() -> None:
    chunk = {"id": "c1", "text": "You should assess your first-aid needs."}
    extraction = Words(
        entities=[
            entity("Employer", "employers'", "group"),
            entity("First-aid needs", "first-aid needs", "concept"),
        ],
        facts=[fact("Employer", "obligation", chunk["text"], object="First-aid needs")],
    )
    mentions, facts, faults = check(chunk, extraction, "A leaflet on employers' duties.")
    assert [item["subject"] for item in facts] == ["employer"] and not faults
    # The description is the summary model's words, so they confirm the party and print nothing.
    assert [m["surface"] for m in mentions] == [None, "first-aid needs"]
    assert mentions[0]["aliases"] == []
    # A context that names no such party leaves the surface nowhere to stand.
    assert check(chunk, extraction)[2] == {"entity_not_in_text": 1, "unknown_entity": 1}


def test_an_entity_no_kept_fact_names_is_left_out() -> None:
    extraction = Words(
        entities=[entity("Manager", "Manager", "group"), entity("Expense claim", "Claims", "work")],
        facts=[
            fact("Manager", "statement", "<td>Manager</td><td>600,000</td>", value="600,000"),
            fact("Expense claim", "obligation", "Claims need a receipt"),
        ],
    )
    mentions, _, rejected = check(CHUNK, extraction)
    assert [m["name"] for m in mentions] == ["Manager"]
    assert rejected == {"place_not_in_passage": 1}


def _joined(*pages: str, how: str = "text") -> dict:
    """The first passage of these pages, each page break judged to cut one piece."""
    return chunk_pages(list(pages), dict.fromkeys(range(len(pages) - 1), how))[0] | {"id": "c1"}


def test_a_rule_a_page_break_cuts_is_proven_by_its_one_passage() -> None:
    chunk = _joined(
        "<p>Governing bodies have duties from 1 September 2014. They must</p>",
        "<p>make reasonable adjustments for disabled pupils.</p>",
    )
    whole = "They must make reasonable adjustments for disabled pupils."
    extraction = Words(
        entities=[entity("Governing body", "Governing bodies", "organization")],
        facts=[
            fact(
                "Governing body",
                "obligation",
                ["Governing bodies have duties from 1 September 2014.", whole],
                constraints=[{"operator": "gteq", "value": "1 September 2014"}],
            ),
            fact("Governing body", "statement", whole, value="2013"),
        ],
    )
    mentions, facts, rejected = check(chunk, extraction)
    assert [m["surface"] for m in mentions] == ["Governing bodies"]
    assert [said(item) for item in facts] == [
        ["Governing bodies have duties from 1 September 2014.", whole]
    ]
    assert rejected == {"value_not_in_place": 1}


@pytest.mark.parametrize(
    ("before", "value", "kept"),
    [
        ("Claims are filed within 14 calendar days", "14 calendar days", True),
        ("Claims are filed within 14 calendar", "14 calendar days", True),
        ("Claims are filed within 14 calendar days", "4 calendar days", False),
        ("Claims are filed within 1.5 calendar days", "5 calendar days", False),
        ("Claims are filed within 14 calendar days", "14 working days", False),
        ("Claims are filed in 14 steps within calendar", "14 calendar days", False),
        ("Claims are filed.", "21 calendar days", False),
    ],
    ids=[
        "on the page before",
        "cut by the page break",
        "a digit lost",
        "a decimal lost",
        "in other words",
        "a number of another thing",
        "only where the fact does not cite it",
    ],
)
def test_a_value_stands_in_the_places_its_fact_cites(before: str, value: str, kept: bool) -> None:
    pages = [f"<p>{before}</p>", "<p>days of returning. A refund takes 21 calendar days.</p>"]
    chunk = next(c for c in chunk_pages(pages, {0: "text"}) if "days of returning" in c["text"]) | {
        "id": "c1"
    }
    extraction = Words(
        entities=[entity("Claim", "Claims", "activity")],
        facts=[fact("Claim", "statement", "days of returning.", value=value)],
    )
    _, facts, rejected = check(chunk, extraction, "Claims")
    assert [item["value"] for item in facts] == ([value] if kept else [])
    assert rejected == ({} if kept else {"value_not_in_place": 1})


def test_an_entity_a_list_names_before_a_page_break_is_found_in_its_one_passage() -> None:
    chunk = _joined(
        "<p>An engineer must report any boilers or fittings that could cause:</p>",
        "<ul><li>poor combustion of gas.</li></ul>",
    )
    extraction = Words(
        entities=[
            entity("Engineer", "engineer", "group"),
            entity("Boiler or fitting", "boilers or fittings", "concept"),
            entity("Chimney", "", "concept"),
        ],
        facts=[
            fact("Engineer", "obligation", "poor combustion of gas.", object="Boiler or fitting"),
            fact("Engineer", "obligation", "poor combustion of gas.", object="Chimney"),
        ],
    )
    mentions, facts, rejected = check(chunk, extraction)
    assert [m["name"] for m in mentions] == ["Engineer", "Boiler or fitting"]
    assert [item["object"] for item in facts] == [mentions[1]["key"]]
    assert rejected == {"entity_not_in_text": 1, "unknown_entity": 1}


def test_two_rules_between_the_same_entities_are_both_kept_and_a_repeat_is_not() -> None:
    chunk = {"id": "c1", "text": "Employers inform employees. Employers consult employees."}
    entities = [entity("Employer", "Employers", "group"), entity("Employee", "employees", "group")]
    inform, consult = (
        fact("Employer", "obligation", quote, object="Employee").model_copy(
            update={"statement": quote}
        )
        for quote in ("Employers inform employees.", "Employers consult employees.")
    )
    _, facts, _ = check(chunk, Words(entities=entities, facts=[inform, consult, inform]))
    assert [item["statement"] for item in facts] == [inform.statement, consult.statement]


def test_a_note_repeated_across_worksheet_tables_is_extracted_once() -> None:
    note = "<p>Note: includes pupils aged 5 to 15.</p>"
    tables = [{"text": f"<h1>Table {n}</h1>\n{note}", "kind": "table"} for n in (1, 2)]
    chunks = [*tables, {"text": note}]
    assert _distinct(chunks, [chunk["text"] for chunk in chunks]) == [
        f"<h1>Table 1</h1>\n{note}",
        "<h1>Table 2</h1>",
        note,
    ]


async def test_a_tables_further_passage_reads_on_from_its_first_and_repeats_no_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[dict] = []

    class Model:
        def with_structured_output(self, *_: object, **__: object) -> "Model":
            return self

        async def ainvoke(self, messages: list, **__: object) -> Extraction:
            asked.append(json.loads(messages[-1][1]))
            return Extraction(entities=[], facts=[])

    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: Model())
    monkeypatch.setattr(extracting.settings, "llm_concurrency", 1)
    chunks = [
        {"text": text, "kind": "table", "table": table, "worksheet": table, "section": table}
        for table in ("t0", "t1")
        for text in (
            f"<h1>{table}</h1>\n<p>Note: counts pupils.</p>",
            "<p>Note: figures are provisional.</p>",
        )
    ]
    chunks.append(
        {"text": "<p>Contact us.</p>", "kind": "text", "worksheet": "t1", "section": "t1"}
    )
    chunks = with_statements(chunks)
    context = {"title": "Pupils", "description": "-"}
    found = await extracting.extract(chunks, context, UsageTracker(), AsyncMock())
    assert len(found) == 5
    # The model reads each token after its number, which the comparison leaves out.
    assert [seen(re.sub(r"⟨\d+⟩", "", call["passage"])) for call in asked] == [
        "t0\nNote: counts pupils.",
        "Note: figures are provisional.",
        # A note the table before states is left out, and a passage of such notes is not asked for.
        "t1",
        "Contact us.",
    ]
    # The passage names each statement it holds by an id, which a fact cites.
    first = re.sub(r"⟨\d+⟩", "", asked[0]["passage"])
    assert '<span id="s2">Note:</span> <span id="s3">counts pupils.</span>' in first


def test_a_name_joins_its_own_entity_and_a_shared_alias_is_judged() -> None:
    parents = {
        "key": "parent",
        "keys": ["carer", "parent"],
        "name": "Parent",
        "type": "group",
        "mentions": [{}],
    }
    carer = {"key": "carer", "id": "ent_carer", "name": "Carer", "type": "concept"}
    stored = [carer, {"key": "parent", "id": "ent_parent", "name": "Parent", "type": "group"}]
    assert _attached([parents], {"parent": "parent"}, stored) == ({"parent": "ent_parent"}, [])
    existing, pairs = _attached([parents], {"parent": "parent"}, [carer])
    assert existing == {} and [b["id"] for _, b in pairs] == ["ent_carer"]


async def test_space_neighbours_of_any_class_need_the_cosine_names_in_one_document_do(
    monkeypatch,
) -> None:
    async def rows(*_: object, **__: object) -> list[dict]:
        near = {"id": "ent_near", "name": "Slips, trips and falls", "type": "concept"}
        loose = {"id": "ent_loose", "name": "Markings", "type": "concept"}
        other = {"id": "ent_other", "name": "Slip and trip check", "type": "activity"}
        scores = ((near, 0.95), (other, 0.95), (loose, 0.85))
        return [row | {"aliases": None, "score": score} for row, score in scores]

    monkeypatch.setattr(resolve, "rows", rows)
    item = {
        "key": "slips and trip",
        "name": "Slips and trips",
        "type": "concept",
        "embedding": [1.0],
    }
    pairs = await resolve._space_pairs([item], "space")
    assert [other["id"] for _, other in pairs] == ["ent_near", "ent_other"]


async def test_a_chunk_reuses_its_extraction_only_for_the_same_request(monkeypatch) -> None:
    asked: list[str] = []

    class Model:
        def with_structured_output(self, *_: object, **__: object) -> "Model":
            return self

        async def ainvoke(self, messages: list, **_: object) -> Extraction:
            asked.append(messages[1][1])
            return Extraction(entities=[], facts=[])

    async def progress(_: int) -> None:
        return None

    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: Model())
    kept: list[str] = []

    async def keep(found: list[dict]) -> None:
        kept.extend(chunk["id"] for chunk in found)

    monkeypatch.setattr(extracting, "keep_extractions", keep)
    chunk, rows = with_statements(
        [
            {"id": "c", "text": "<p>Visitors sign in.</p>", "section": None},
            {
                "id": "r",
                "text": "<table><tr><td>a</td><td>1</td></tr></table>",
                "section": None,
                "kind": "rows",
            },
        ]
    )
    context = {"title": "Policy", "description": "-"}
    await extracting.extract([chunk, rows], context, UsageTracker(), progress)
    await extracting.extract([chunk, rows], context, UsageTracker(), progress)
    # Both runs name the one kept answer on the passage, and table rows are never asked.
    assert len(asked) == 1 and chunk["extraction_answer"] and "extraction_answer" not in rows
    assert kept == ["c", "c"]
    await extracting.extract(
        [chunk], {**context, "description": "Site rules"}, UsageTracker(), progress
    )
    assert len(asked) == 2
    moved = ALIASES["extract"]._replace(model="openai/another-model")
    monkeypatch.setitem(ALIASES, "extract", moved)
    await extracting.extract(
        [chunk], {**context, "description": "Site rules"}, UsageTracker(), progress
    )
    assert len(asked) == 3


def _visitors(first_word: str) -> Extraction:
    """An answer for `Visitors sign in.` under the title `Policy`, whose words are 3 to 5."""
    surface = Stretch(first=3, first_word=first_word, last=3, last_word="Visitors")
    visitor = ExtractedEntity(id="v", name="Visitor", surface=surface, type="group")
    sign = ExtractedFact(
        subject="v",
        force="obligation",
        action="sign in",
        object=None,
        statement="Visitors sign in.",
        places=["s1"],
    )
    return Extraction(entities=[visitor], facts=[sign])


async def test_a_refused_extraction_is_repaired_part_by_part_and_only_a_checked_one_is_kept(
    monkeypatch, lineage_records: dict
) -> None:
    sent: list[list] = []
    answers: list[Extraction | Repair] = []

    class Model:
        def __init__(self, schema: type | None = None) -> None:
            self.schema = schema

        def with_structured_output(self, schema: type, **_: object) -> "Model":
            return Model(schema)

        async def ainvoke(self, messages: list, **_: object) -> Extraction | Repair:
            sent.append(messages)
            answer = answers.pop(0)
            assert isinstance(answer, self.schema)
            return answer

    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: Model())
    [chunk] = with_statements([{"id": "c", "text": "<p>Visitors sign in.</p>", "section": None}])
    context = {"title": "Policy", "description": "-"}
    fixed = Repair(entities=_visitors("Visitors").entities, facts=[])
    answers[:] = [_visitors("Sign"), fixed]
    [(mentions, facts)] = await extracting.extract([chunk], context, UsageTracker(), AsyncMock())
    assert [m["surface"] for m in mentions] == ["Visitors"] and len(facts) == 1
    # The repair holds the refused answer and the parts its faults name, and the rest stands.
    (_, refused), (_, asked) = sent[-1][2:]
    assert json.loads(refused)["entities"][0]["surface"]["first_word"] == "Sign"
    assert "Give only the parts these faults name" in asked
    assert "word 3 is 'Visitors', not 'Sign'" in asked
    store = lineage_records["answers"].rows
    kept = store[chunk["extraction_answer"]]
    assert Extraction.model_validate(kept["answer"]) == _visitors("Visitors")
    # The refused answer is kept beside the repaired one it was derived into.
    assert [Extraction.model_validate(a) for a in kept["tries"]][0] == _visitors("Sign")
    key = kept["request"]
    # A repair naming a fact the answer doesn't hold is refused with the faults it left.
    store.clear()
    stray = Repair(entities=[], facts=[Replacement(number=5, fact=_visitors("Visitors").facts[0])])
    answers[:] = [_visitors("Sign"), stray, fixed]
    await extracting.extract([chunk], context, UsageTracker(), AsyncMock())
    asked = sent[-1][-1][1]
    assert "puts right facts [5]" in asked and "word 3 is 'Visitors', not 'Sign'" in asked
    # A repair that puts nothing right fails the passage at the bound, and nothing is kept.
    store.clear()
    answers[:] = [_visitors("Sign"), *[Repair(entities=[], facts=[])] * REASKS]
    with pytest.raises(Refused, match="^Passage 0: 2 parts of its extraction failed"):
        await extracting.extract([chunk], context, UsageTracker(), AsyncMock())
    assert not store and not answers
    # A kept answer that its checks now refuse stays for what was made from it, and is asked afresh.
    refused = {"_id": "old", "request": key, "answer": _visitors("Sign").model_dump(mode="json")}
    store["old"] = refused | {"at": "2026-01-01", "activities": ["earlier"]}
    answers[:] = [_visitors("Visitors")]
    await extracting.extract([chunk], context, UsageTracker(), AsyncMock())
    assert not answers and chunk["extraction_answer"] != "old" and len(store) == 2


def test_a_repair_puts_parts_in_place_by_id_and_number_and_refuses_strays() -> None:
    answer = _visitors("Sign")
    other = answer.facts[0].model_copy(update={"statement": "Visitors sign out."})
    repair = Repair(
        entities=[
            *_visitors("Visitors").entities,
            ExtractedEntity(**vars(answer.entities[0]) | {"id": "w"}),
        ],
        facts=[Replacement(number=1, fact=other)],
    )
    found = extracting.repaired(answer, repair)
    assert [e.id for e in found.entities] == ["v", "w"]
    assert found.entities[0].surface.first_word == "Visitors"
    assert [f.statement for f in found.facts] == ["Visitors sign out."]
    with pytest.raises(ValueError, match="more than once"):
        extracting.repaired(answer, repair.model_copy(update={"facts": repair.facts * 2}))
    with pytest.raises(ValueError, match="facts \\[0\\]"):
        extracting.repaired(answer, Repair(entities=[], facts=[Replacement(number=0, fact=other)]))


def test_a_fact_links_the_further_entities_the_model_names_for_it() -> None:
    chunk = {
        "id": "c1",
        "text": "<p>Employers assess risks to employees, contractors and customers.</p>",
    }
    parties = [("Employee", "employees"), ("Contractor", "contractors"), ("Customer", "customers")]
    duty = fact("Employer", "obligation", chunk["text"], object="Risk assessment")
    duty.statement = "Employers assess risks to employees, contractors and customers."
    duty.names = ["Employee", "Contractors", "customer", "Supplier"]
    extraction = Words(
        entities=[
            entity("Employer", "Employers", "group"),
            entity("Risk assessment", "assess risks", "activity"),
            *(entity(name, surface, "group") for name, surface in parties),
        ],
        facts=[duty],
    )
    mentions, [kept], rejected = check(chunk, extraction)
    assert kept["names"] == ["contractor", "customer", "employee"]
    # A name the model lists that its entities hold no such name is counted, never guessed at.
    assert rejected == {"unknown_name": 1}
    assert {m["name"] for m in mentions} == {
        "Employer",
        "Risk assessment",
        "Employee",
        "Contractor",
        "Customer",
    }


def test_a_fact_links_no_entity_its_sentence_only_seems_to_name() -> None:
    said = "Provision is ready whenever people are at work."
    chunk = {"id": "c1", "text": f"<p>These people give first aid. {said}</p>"}
    helpers = entity("First-aid people", "people", "group")
    provision = entity("First-aid provision", "Provision", "concept")
    ready = fact("First-aid provision", "statement", said, value="whenever people are at work")
    ready.statement = said
    _, [kept], _ = check(chunk, Words(entities=[helpers, provision], facts=[ready]))
    assert kept["names"] == []


def test_a_fact_cites_one_statement_of_a_cell_under_the_cells_titles() -> None:
    text = (
        "<table><tr><th>Hazard</th><th>Controls</th></tr><tr><td>Electrical</td>"
        "<td>• Lamps are 24 V.<br/>• Tools are tested annually.</td></tr></table>"
    )
    parts = {"1": [["•", "Lamps are 24 V.", False], ["•", "Tools are tested annually.", False]]}
    held = [
        {
            "kind": "row",
            "label": "",
            "text": "<tr><th>Hazard</th><th>Controls</th></tr>",
            "block": 0,
        },
        {"kind": "row", "label": "", "text": "<tr>…</tr>", "block": 1, "parts": parts},
    ]
    chunk = {"id": "c1", "text": text, "statements": json.dumps(held)}
    shown = pointing.places(chunk)[1]
    row = [place.text for place in shown.values() if place.rows & shown["s2"].rows]
    assert shown["s2"].titles == ("Controls",) and "Electrical" in row
    tested = fact("Tool", "statement", "", value="annually").model_copy(update={"places": ["s2"]})
    extraction = Words(entities=[entity("Tool", "Tools", "concept")], facts=[tested])
    [kept] = extracting.check(chunk, pointed(chunk, extraction), about())[1]
    assert (said(kept), kept["titles"]) == (["• Tools are tested annually."], ["Controls"])
    # A value from another statement of the same cell no longer passes.
    volts = tested.model_copy(update={"value": "24 V"})
    moved = extraction.model_copy(update={"facts": [volts]})
    faults = extracting.check(chunk, pointed(chunk, moved), about())[2]
    assert [fault.reason for fault in faults] == ["value_not_in_place"]


def test_a_fact_quotes_each_place_on_the_page_that_prints_it() -> None:
    first, second = (
        "<p>An engineer must report a fitting that could cause:</p>",
        "<ul><li>a leak.</li></ul>",
    )
    chunk = chunk_pages([first, second], {0: "text"})[0] | {"id": "c1"}
    shows = ["An engineer must report a fitting that could cause:", "a leak."]
    extraction = Words(
        entities=[entity("Engineer", "engineer", "group")],
        facts=[fact("Engineer", "obligation", shows)],
    )
    [kept] = check(stated(chunk), extraction)[1]
    assert [(quote["text"], quote["page"]) for quote in kept["quotes"]] == [
        ("An engineer must report a fitting that could cause:", 1),
        ("a leak.", 2),
    ]


def test_the_model_reads_each_word_after_its_number_and_a_stretch_stays_in_one_place() -> None:
    chunk = stated({"id": "c1", "text": "<p>Claims are paid.</p><p>Forms are kept.</p>"})
    marked, shown = pointing.places(chunk)
    read = pointing.fields({"title": "Claims", "description": "-"}, chunk)
    found = pointing.numbering(read, shown)
    seen_by_model = pointing.asked(read, marked, shown)
    # The title, description and section are numbered first, in the order the model reads them.
    assert (seen_by_model["title"], seen_by_model["section"]) == ("⟨0⟩Claims", "⟨2⟩-")
    assert "⟨3⟩Claims ⟨4⟩are ⟨5⟩paid." in seen_by_model["passage"]
    assert "⟨6⟩Forms" in seen_by_model["passage"]
    assert pointing.said(_anchored(found, 3, 5), found) == ("s1", "Claims are paid.")
    assert pointing.said(_anchored(found, 0, 0), found) == ("title", "Claims")
    # A stretch that runs from one statement into the next stands in no place.
    with pytest.raises(ValueError, match="do not stand in one"):
        pointing.said(_anchored(found, 5, 6), found)
    # A number that names another word than the one the model gives with it is caught.
    misnumbered = _anchored(found, 3, 5).model_copy(update={"last_word": "are"})
    with pytest.raises(ValueError, match="word 5 is 'paid.', not 'are'"):
        pointing.said(misnumbered, found)
    # A word given with other case or the signs its sentence prints against it is the same word.
    loose = _anchored(found, 3, 5).model_copy(update={"first_word": "claims", "last_word": "paid"})
    assert pointing.said(loose, found)[1] == "Claims are paid."


@pytest.mark.parametrize(
    ("condition", "kept"),
    [
        ("Ibuprofen", True),
        ("adults", True),
        ("400 mg", True),
        ("Hospital wards", True),
        ("Unrelated", False),
    ],
)
def test_a_condition_stands_in_its_row_or_what_names_its_table_and_nowhere_else(
    condition: str, kept: bool
) -> None:
    text = (
        "<h2>Doses for adults</h2><table><tr><th>Drug</th><th>Dose</th></tr>"
        "<tr><td>Ibuprofen</td><td>400 mg</td></tr></table><p>Unrelated text.</p>"
    )
    chunk = stated({"id": "c1", "text": text, "section": "Hospital wards"})
    shown = pointing.places(chunk)[1]
    found = pointing.numbering(pointing.fields(about(), chunk), shown)
    dose = next(key for key, place in shown.items() if place.text == "400 mg")
    extraction = Extraction(
        entities=[
            ExtractedEntity(
                id="e1", name="Ibuprofen", surface=_stretch("Ibuprofen", found), type="concept"
            )
        ],
        facts=[
            ExtractedFact(
                subject="e1",
                force="statement",
                action="is given",
                object=None,
                constraints=[Constraint(operator="eq", value=_stretch(condition, found))],
                statement="Ibuprofen is given at 400 mg.",
                places=[dose],
            )
        ],
    )
    _, facts, faults = extracting.check(chunk, extraction, about())
    assert [c["value"] for f in facts for c in f["constraints"]] == ([condition] if kept else [])
    assert [fault.reason for fault in faults] == ([] if kept else ["constraint_not_in_place"])


@pytest.mark.parametrize(
    ("first", "last", "held"),
    [
        (0, 1, "Information Type"),
        (0, 2, ""),
        (0, 3, "Information Type (Records Management)"),
        (2, 3, "(Records Management)"),
        (3, 4, ""),
    ],
)
def test_a_stretch_never_holds_one_bracket_of_a_pair_without_the_other(
    first: int, last: int, held: str
) -> None:
    chunk = stated({"id": "c1", "text": "<p>Information Type (Records Management) is kept.</p>"})
    found = pointing.numbering(pointing.fields(about(), chunk), pointing.places(chunk)[1])
    texts = [found.units["s1"].text[slice(*span)] for span in found.units["s1"].tokens]
    assert texts[:5] == ["Information", "Type", "(Records", "Management)", "is"]
    start = [key for key, _ in found.at].index("s1")
    stretch = _anchored(found, start + first, start + last)
    if held:
        assert pointing.said(stretch, found)[1] == held
    else:
        with pytest.raises(ValueError, match="one bracket of a pair"):
            pointing.said(stretch, found)


async def test_an_extraction_that_fails_on_one_passage_names_no_answer_on_any(monkeypatch) -> None:
    class Model:
        def __init__(self, schema: type | None = None) -> None:
            self.schema = schema

        def with_structured_output(self, schema: type, **_: object) -> "Model":
            return Model(schema)

        async def ainvoke(self, messages: list, **_: object) -> Extraction | Repair:
            if self.schema is Repair:
                return Repair(entities=[], facts=[])
            empty = Extraction(entities=[], facts=[])
            return _visitors("Sign") if "Visitors" in messages[1][1] else empty

    kept = AsyncMock()
    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: Model())
    monkeypatch.setattr(extracting, "keep_extractions", kept)
    chunks = with_statements(
        [
            {"id": "a", "text": "<p>Keep exits clear.</p>", "section": None},
            {"id": "b", "text": "<p>Visitors sign in.</p>", "section": None},
        ]
    )
    with pytest.raises(Refused):
        context = {"title": "Policy", "description": "-"}
        await extracting.extract(chunks, context, UsageTracker(), AsyncMock())
    # The stage commits as one write, so the passage that passed is not written alone.
    kept.assert_not_awaited()
