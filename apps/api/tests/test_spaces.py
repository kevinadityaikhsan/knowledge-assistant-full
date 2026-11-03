from knowledge_assistant.retrieval.search import lucene_words
from knowledge_assistant.spaces.facts import assemble


def _ref(entity_id: str) -> dict:
    return {"id": entity_id, "name": entity_id.upper(), "type": "role"}


def test_paths_list_their_entities_and_the_facts_between_them() -> None:
    found = [{"entities": ["a", "b", "c"], "facts": ["f1", "f2"]}]
    facts = {"f1": {"id": "f1"}, "f2": {"id": "f2"}}
    entities = {key: _ref(key) for key in "abc"}

    paths = assemble(found, facts, entities)

    assert [entity["id"] for entity in paths[0]["entities"]] == ["a", "b", "c"]
    assert [fact["id"] for fact in paths[0]["facts"]] == ["f1", "f2"]


def test_a_path_whose_fact_is_gone_is_left_out() -> None:
    found = [
        {"entities": ["a", "b"], "facts": ["f1"]},
        {"entities": ["a", "c", "b"], "facts": ["gone", "f2"]},
    ]
    facts = {"f1": {"id": "f1"}, "f2": {"id": "f2"}}
    entities = {key: _ref(key) for key in "abc"}

    assert len(assemble(found, facts, entities)) == 1


def test_search_words_become_prefixes_and_close_spellings() -> None:
    assert lucene_words("Petty cash") == "(petty* OR petty~) AND (cash* OR cash~)"
    assert lucene_words("HR") == "hr*"
    assert lucene_words("EC-01?") == "ec* AND 01*"
    assert lucene_words("  ") == ""
