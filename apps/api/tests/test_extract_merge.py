from types import SimpleNamespace

import pytest

from knowledge_assistant.indexing import extract as extracting
from knowledge_assistant.indexing import resolve
from knowledge_assistant.indexing.extract import (
    ExtractedEntity,
    ExtractedFact,
    Extraction,
    _distinct,
    check,
    group,
    preceding,
)
from knowledge_assistant.indexing.resolve import _attached, _document_pairs, _find, _join, _meet
from knowledge_assistant.knowledge.graph_store import entity_row
from knowledge_assistant.knowledge.identity import canonical, entity_id, identity_key
from knowledge_assistant.usage.tracker import UsageTracker

CHUNK = {
    "id": "c1",
    "text": (
        "## 3. Expense claims and approval\n"
        "Claims are submitted with the Expense Claim Form (EC-01) within 14 calendar days after "
        "returning.\n\n| Grade | Domestic allowance (IDR/day)\n| Manager | 600,000"
    ),
}


def entity(name: str, surface: str, type_: str) -> ExtractedEntity:
    return ExtractedEntity(name=name, surface=surface, type=type_)


def fact(subject: str, predicate: str, quote: str, **fields: str | None) -> ExtractedFact:
    values = {"object": None, "value": None, "condition": None} | fields
    return ExtractedFact(
        subject=subject, predicate=predicate, statement="A statement.", quote=quote, **values
    )


EXTRACTION = Extraction(
    entities=[
        entity("Expense claim", "Claims", "process"),
        entity("Expense Claim Form (EC-01)", "Expense Claim Form (EC-01)", "form"),
        entity("Manager", "Manager", "role"),
        entity("Ghost", "Ghost entity", "concept"),
    ],
    facts=[
        fact(
            "Expense claim",
            "uses",
            "Claims are submitted with the Expense Claim Form (EC-01)",
            object="Expense Claim Form (EC-01)",
        ),
        fact(
            "Expense claim",
            "has_deadline",
            "within 14 calendar days after returning",
            value="within 14 calendar days after returning",
        ),
        fact(
            "Manager",
            "has_limit",
            "| Manager | 600,000",
            value="600,000 IDR/day",
            condition="Domestic allowance",
        ),
        fact("Manager", "has_limit", "| Manager | 600,000", value="650,000 IDR/day"),
        fact("Manager", "approves", "Claims are submitted", object="Expense claim"),
        fact("Expense claim", "approves", "Claims are submitted", object="Manager"),
        fact("Ghost", "requires", "Claims are submitted", object="Expense claim"),
        fact("Expense claim", "requires", "Claims are paid weekly", object="Manager"),
        fact("Expense claim", "requires", "Claims are submitted"),
        fact(
            "expense claim",
            "uses",
            "Claims are submitted with the Expense Claim Form (EC-01)",
            object="EC-01 form",
        ),
    ],
)


def test_identity_keys_ignore_case_dashes_articles_and_plurals() -> None:
    assert canonical("The Directors") == canonical("director")
    assert canonical("Laporan Rugi-Laba") == canonical("laporan rugi – laba")
    assert canonical("Process") == "process" and canonical("Kas") == "kas"
    assert canonical("Local authorities") == canonical("local authority") == "local authority"
    assert canonical("Governing bodies") == canonical("governing body")
    assert identity_key("Expense Claim Form (EC-01)") == identity_key("ec-01") == "code:EC-01"
    # PDF text often carries typographic or full-width dashes inside codes.
    for dash in "‐‑–−－":
        assert identity_key(f"Expense Claim Form (EC{dash}01)") == "code:EC-01"
    assert identity_key("form PC-01") != identity_key("form PC-02")
    assert entity_id("finance", "petty cash") != entity_id("hr", "petty cash")


def test_check_keeps_what_the_chunk_shows() -> None:
    mentions, facts, rejected = check(CHUNK, EXTRACTION)

    assert sorted(m["name"] for m in mentions) == [
        "Expense Claim Form (EC-01)",
        "Expense claim",
        "Manager",
    ]
    assert dict(rejected) == {
        "entity_not_in_text": 1,
        "number_not_in_quote": 1,
        "unknown_entity": 2,
        "quote_not_in_text": 1,
    }
    found = {(f["subject"], f["predicate"], f["object"], f["value"]) for f in facts}
    assert found == {
        ("expense claim", "uses", "code:EC-01", None),
        ("expense claim", "has_deadline", None, "within 14 calendar days after returning"),
        ("manager", "has_limit", None, "600,000 IDR/day"),
        ("manager", "approves", "expense claim", None),
        # Only a role or a department approves, so another subject relates instead.
        ("expense claim", "related_to", "manager", None),
        ("expense claim", "requires", None, None),
    }


def test_a_definition_without_a_second_entity_stays_a_definition() -> None:
    chunk = {"id": "c1", "text": "An accident is an unintended incident that causes injury."}
    accident = entity("Accident", "accident", "concept")
    meaning = "an unintended incident that causes injury"
    stated = Extraction(
        entities=[accident], facts=[fact("Accident", "defined_as", chunk["text"], value=meaning)]
    )
    [kept] = check(chunk, stated)[1]
    assert (kept["predicate"], kept["value"]) == ("defined_as", meaning)


@pytest.mark.parametrize(
    ("type_", "kept"), [("organization", "responsible_for"), ("concept", "related_to")]
)
def test_an_organization_carries_duties_and_a_concept_does_not(type_: str, kept: str) -> None:
    chunk = {"id": "c1", "text": "Schools keep an attendance register."}
    extraction = Extraction(
        entities=[
            entity("School", "Schools", type_),
            entity("Attendance register", "attendance register", "document"),
        ],
        facts=[fact("School", "responsible_for", chunk["text"], object="Attendance register")],
    )
    assert check(chunk, extraction)[1][0]["predicate"] == kept


def test_mentions_group_by_identity_key() -> None:
    mentions = [
        {"key": "director", "name": "Directors", "type": "role", "aliases": []},
        {"key": "director", "name": "Director", "type": "role", "aliases": ["Dir."]},
        {"key": "code:EC-01", "name": "EC-01", "type": "form", "aliases": []},
        {"key": "code:EC-01", "name": "Expense Claim Form (EC-01)", "type": "form", "aliases": []},
    ]
    groups = {g["key"]: g for g in group(mentions)}

    assert groups["director"]["name"] == "Directors"
    assert groups["director"]["aliases"] == ["Dir.", "Director"]
    assert groups["director"]["keys"] == ["dir", "director"]
    assert groups["code:EC-01"]["name"] == "Expense Claim Form (EC-01)"


def test_only_near_names_of_one_type_go_to_the_judge() -> None:
    def item(name: str, type_: str, vector: list[float]) -> dict:
        return {"key": name.casefold(), "name": name, "type": type_, "embedding": vector}

    hr = item("HR", "department", [1.0, 0.0])
    human = item("Human resource", "department", [0.96, 0.28])
    desk = item("IT desk", "department", [0.0, 1.0])
    portal = item("HR portal", "system", [1.0, 0.0])
    pc01 = item("Form PC-01", "form", [0.0, 1.0])
    pc02 = item("Form PC-02", "form", [0.0, 1.0])
    groups = [hr, human, desk, portal, pc01, pc02]
    parent = {g["key"]: g["key"] for g in groups}

    pairs = _document_pairs(groups, parent)
    # Same type and close, but different codes: never one form.
    assert [(a["key"], b["key"]) for a, b in pairs] == [("hr", "human resource")]

    # A shared name is worth a judgment even where the names are far apart.
    desk |= {"keys": ["it desk", "hr"]}
    assert [b["key"] for _, b in _document_pairs([hr | {"keys": ["hr"]}, desk], parent)] == [
        "it desk"
    ]

    # One thing can be given two types, while codes that differ are two things under any name.
    survey = item("Labour Force Survey", "process", [1.0, 0.0]) | {"keys": ["lfs"]}
    lfs = item("LFS", "concept", [0.0, 1.0]) | {"keys": ["lfs"]}
    second = item("LFS-2", "concept", [0.0, 1.0]) | {"keys": ["lfs"]}
    third = item("LFS-3", "process", [0.0, 1.0]) | {"keys": ["lfs"]}
    named = {g["key"]: g["key"] for g in (survey, lfs, second, third)}
    assert _document_pairs([survey, lfs], named) == [(survey, lfs)]
    assert _document_pairs([second, third], named) == []

    existing: dict[str, str] = {}
    _join(parent, existing, hr, human)
    _join(parent, existing, human, {"id": "ent_known", "existing": True})
    assert _find(parent, "human resource") == _find(parent, "hr") == "hr"
    assert existing == {"hr": "ent_known"}
    assert _document_pairs(groups, parent) == []


def test_an_entity_is_derived_from_its_mentions() -> None:
    record = {
        "id": "ent_1",
        "documents": ["d1", "d2"],
        "mentions": [
            {"name": "HR portal", "surface": "HR portal", "aliases": [], "type": "system"},
            {"name": "portal HR", "surface": "portal HR", "aliases": ["HR"], "type": "system"},
            {"name": "HR portal", "surface": "the HR portal", "aliases": [], "type": "concept"},
        ],
    }
    row = entity_row(record)

    assert row["name"] == "HR portal" and row["type"] == "system"
    assert row["aliases"] == ["HR", "portal HR"]
    assert row["keys"] == ["hr", "hr portal", "portal hr"]
    assert row["documents"] == ["d1", "d2"]
    assert entity_row({"id": "ent_2", "documents": [], "mentions": []}) is None


def test_article_and_punctuation_aliases_give_no_identity_key() -> None:
    manager = ExtractedEntity(name="Manager", surface="Manager", type="role", aliases=["The", "-"])
    rate = fact("Manager", "has_value", "Manager | 600,000", value="600,000")
    mentions, _, _ = check(CHUNK, Extraction(entities=[manager], facts=[rate]))
    assert mentions[0]["aliases"] == []
    assert group(mentions)[0]["keys"] == ["manager"]
    record = {
        "id": "ent_1",
        "documents": ["d1"],
        "mentions": [{"name": "Manager", "surface": "the", "aliases": ["A", "--"], "type": "role"}],
    }
    row = entity_row(record)
    assert row["aliases"] == [] and row["keys"] == ["manager"]


def test_empty_names_and_surfaces_do_not_invent_entities() -> None:
    extraction = Extraction(
        entities=[
            entity("Ghost", "", "concept"),
            entity("", "Manager", "role"),
            entity("Manager", "", "role"),
        ],
        facts=[fact("Manager", "has_value", "Manager | 600,000", value="600,000")],
    )
    mentions, _, rejected = check(CHUNK, extraction)
    assert [(m["name"], m["surface"]) for m in mentions] == [("Manager", "Manager")]
    assert rejected["entity_not_in_text"] == 2


@pytest.mark.parametrize("quote", ["", "   ", "** | **"])
def test_empty_normalized_quotes_are_rejected(quote: str) -> None:
    extraction = Extraction(
        entities=[entity("Manager", "Manager", "role")],
        facts=[fact("Manager", "has_value", quote, value="Unlimited paid leave")],
    )
    _, facts, rejected = check(CHUNK, extraction)
    assert facts == []
    assert rejected["quote_not_in_text"] == 1


@pytest.mark.parametrize(
    ("source", "value", "kept"),
    [
        ("1.5", "15", False),
        ("1.5", "1.5", True),
        ("1,5", "15", False),
        ("1,500", "1500", False),
        ("1,500", "1,500", True),
        ("1.500,25", "1.500,25", True),
        ("-15", "15", False),
        ("−15", "-15", True),
        ("2025/26.¹ The", "2025/26", True),
        ("1996/97–2013", "2013", True),
        ("early-2020", "-2020", False),
        ("2018/19 (3)", "2017/18", False),
    ],
)
def test_numeric_validation_preserves_source_separators(
    source: str, value: str, kept: bool
) -> None:
    chunk = {"id": "rate", "text": f"The Manager rate is {source} USD per kilometre."}
    extraction = Extraction(
        entities=[entity("Manager", "Manager", "role")],
        facts=[fact("Manager", "has_value", chunk["text"], value=f"{value} USD per kilometre")],
    )
    _, facts, rejected = check(chunk, extraction)
    assert bool(facts) == kept
    assert rejected["number_not_in_quote"] == (0 if kept else 1)


def test_a_year_before_a_footnote_mark_proves_a_condition() -> None:
    chunk = {"id": "c1", "text": "126 workers were killed in 2025/26.² Accidents fell.³"}
    killed = fact("Worker", "has_value", "126 workers were killed", value="126")
    facts = [killed.model_copy(update={"condition": year}) for year in ("2025/26", "2024/25")]
    extraction = Extraction(entities=[entity("Worker", "workers", "role")], facts=facts)
    _, kept, rejected = check(chunk, extraction)
    assert [item["condition"] for item in kept] == ["2025/26"]
    assert rejected == {"number_not_in_text": 1}


def test_a_quote_may_leave_out_the_line_breaks_of_its_table_cell() -> None:
    chunk = {"id": "c1", "text": "| Manager | Holds<br> team meetings<br/>weekly |"}
    extraction = Extraction(
        entities=[entity("Manager", "Manager", "role")],
        facts=[fact("Manager", "responsible_for", "Holds team meetings weekly")],
    )
    assert len(check(chunk, extraction)[1]) == 1


def test_groups_that_share_a_code_meet_and_those_sharing_a_name_are_judged() -> None:
    claim = {"key": "claim form", "keys": ["claim form", "code:EC-01"]}
    expense = {"key": "expense form", "keys": ["code:EC-01", "expense form"]}
    manager = {"key": "manager", "keys": ["manager"]}
    parent = _meet([claim, expense, manager])
    assert _find(parent, "claim form") == _find(parent, "expense form")
    assert _find(parent, "manager") == "manager"
    boss = {"key": "boss", "keys": ["boss", "manager"]}
    assert _find(_meet([manager, boss]), "boss") == "boss"


def test_names_with_entities_of_their_own_stay_apart() -> None:
    parent = {"parent": "parent", "carer": "carer"}
    existing = {"parent": "ent_parent", "carer": "ent_carer"}
    _join(parent, existing, {"key": "parent"}, {"key": "carer"})
    assert _find(parent, "carer") == "carer"


def test_the_party_a_document_addresses_carries_its_duties_without_its_pronoun() -> None:
    chunk = {"id": "c1", "text": "You should assess your first-aid needs."}
    extraction = Extraction(
        entities=[
            entity("Employer", "You", "role"),
            entity("First-aid needs", "first-aid needs", "concept"),
        ],
        facts=[fact("Employer", "responsible_for", chunk["text"], object="First-aid needs")],
    )
    mentions, facts, _ = check(chunk, extraction, "A leaflet on employers' duties.")
    assert [item["subject"] for item in facts] == ["employer"]
    assert "You" not in [name for m in mentions for name in (m["surface"], *m["aliases"])]
    assert check(chunk, extraction)[2]["unknown_entity"] == 0


def test_an_entity_no_kept_fact_names_is_left_out() -> None:
    extraction = Extraction(
        entities=[entity("Manager", "Manager", "role"), entity("Expense claim", "Claims", "form")],
        facts=[
            fact("Manager", "has_value", "Manager | 600,000", value="600,000"),
            fact("Expense claim", "requires", "Claims need a receipt"),
        ],
    )
    mentions, _, rejected = check(CHUNK, extraction)
    assert [m["name"] for m in mentions] == ["Manager"]
    assert rejected == {"quote_not_in_text": 1}


def test_a_rule_cut_by_the_passage_break_is_proven_by_both_passages() -> None:
    before = "Governing bodies have duties from 1 September 2014. They must"
    chunk = {"id": "c2", "text": "make reasonable adjustments for disabled pupils."}
    extraction = Extraction(
        entities=[entity("Governing body", "Governing bodies", "organization")],
        facts=[
            fact("Governing body", "responsible_for", chunk["text"], condition="From 2014"),
            fact("Governing body", "responsible_for", "Governing bodies have duties"),
            fact("Governing body", "has_value", chunk["text"], value="2014"),
        ],
    )
    mentions, facts, rejected = check(chunk, extraction, before=before)
    assert [m["surface"] for m in mentions] == ["Governing body"]
    assert [item["quote"] for item in facts] == [chunk["text"]]
    assert rejected == {"quote_not_in_text": 1, "number_not_in_quote": 1}
    assert check(chunk, extraction)[1] == []


def test_an_entity_is_found_in_the_words_the_passage_before_writes_it_in() -> None:
    before = "An engineer must report any boilers or fittings that could cause:"
    chunk = {"id": "c2", "text": "poor combustion of gas."}
    extraction = Extraction(
        entities=[
            entity("Engineer", "engineer", "role"),
            entity("Boiler or fitting", "boilers or fittings", "concept"),
            entity("Chimney", "", "concept"),
        ],
        facts=[
            fact("Engineer", "responsible_for", chunk["text"], object="Boiler or fitting"),
            fact("Engineer", "responsible_for", chunk["text"], object="Chimney"),
        ],
    )
    mentions, facts, rejected = check(chunk, extraction, before=before)
    assert [m["name"] for m in mentions] == ["Engineer", "Boiler or fitting"]
    assert [item["object"] for item in facts] == [mentions[1]["key"]]
    assert rejected == {"entity_not_in_text": 1, "unknown_entity": 1}


def test_each_passage_is_read_after_the_page_or_part_of_a_worksheet_it_continues() -> None:
    pages = [{"text": "One"}, {"text": "Two"}, {"text": "Three"}]
    assert preceding(pages) == ["", "One", "Two"]
    parts = [("Costs", "table"), ("Costs", "text"), ("Notes", "text"), ("Notes", "text")]
    sheets = [{"text": str(n), "worksheet": w, "kind": k} for n, (w, k) in enumerate(parts)]
    assert preceding(sheets) == ["", "0", "", "2"]
    assert preceding([]) == []


def test_two_rules_between_the_same_entities_are_both_kept_and_a_repeat_is_not() -> None:
    chunk = {"id": "c1", "text": "Employers inform employees. Employers consult employees."}
    entities = [entity("Employer", "Employers", "role"), entity("Employee", "employees", "role")]
    inform, consult = (
        fact("Employer", "responsible_for", quote, object="Employee").model_copy(
            update={"statement": quote}
        )
        for quote in ("Employers inform employees.", "Employers consult employees.")
    )
    _, facts, _ = check(chunk, Extraction(entities=entities, facts=[inform, consult, inform]))
    assert [item["statement"] for item in facts] == [inform.statement, consult.statement]


def test_a_note_repeated_across_worksheet_tables_is_extracted_once() -> None:
    note = "Note: includes pupils aged 5 to 15."
    tables = [{"text": f"Table {n}\n{note}", "kind": "table"} for n in (1, 2)]
    assert _distinct([*tables, {"text": note}]) == [f"Table 1\n{note}", "Table 2", note]


def test_a_name_joins_its_own_entity_and_a_shared_alias_is_judged() -> None:
    parents = {
        "key": "parent",
        "keys": ["carer", "parent"],
        "name": "Parent",
        "type": "role",
        "mentions": [{}],
    }
    carer = {"key": "carer", "id": "ent_carer", "name": "Carer", "type": "concept"}
    stored = [carer, {"key": "parent", "id": "ent_parent", "name": "Parent", "type": "role"}]
    assert _attached([parents], _meet([parents]), stored) == ({"parent": "ent_parent"}, [])
    existing, pairs = _attached([parents], _meet([parents]), [carer])
    assert existing == {} and [b["id"] for _, b in pairs] == ["ent_carer"]


async def test_space_neighbours_need_the_same_cosine_as_names_in_one_document(monkeypatch) -> None:
    class Result:
        def __init__(self, rows: list[dict]) -> None:
            self.rows = rows

        def __aiter__(self):
            async def records():
                for row in self.rows:
                    yield SimpleNamespace(data=lambda row=row: row)

            return records()

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def run(self, *_: object, **__: object) -> Result:
            near = {"id": "ent_near", "name": "Slips, trips and falls", "type": "concept"}
            loose = {"id": "ent_loose", "name": "Markings", "type": "concept"}
            other = {"id": "ent_other", "name": "Slip and trip check", "type": "process"}
            scores = ((near, 0.95), (other, 0.95), (loose, 0.85))
            return Result([row | {"aliases": None, "score": score} for row, score in scores])

    monkeypatch.setattr(resolve, "driver", SimpleNamespace(session=Session))
    item = {
        "key": "slips and trip",
        "name": "Slips and trips",
        "type": "concept",
        "embedding": [1.0],
    }
    pairs = await resolve._space_pairs([item], "space")
    assert [other["id"] for _, other in pairs] == ["ent_near"]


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

    async def keep(found: dict) -> None:
        kept.append(found["id"])

    monkeypatch.setattr(extracting, "keep_extraction", keep)
    chunk = {"id": "c", "text": "Visitors sign in.", "section": None}
    rows = {"id": "r", "text": "| a | 1 |", "section": None, "kind": "rows"}
    context = {"title": "Policy", "description": "-"}
    await extracting.extract([chunk, rows], context, UsageTracker(), progress)
    await extracting.extract([chunk, rows], context, UsageTracker(), progress)
    assert len(asked) == 1 and chunk["extraction_key"] and "extraction" not in rows
    assert kept == ["c"]
    await extracting.extract(
        [chunk], {**context, "description": "Site rules"}, UsageTracker(), progress
    )
    assert len(asked) == 2
