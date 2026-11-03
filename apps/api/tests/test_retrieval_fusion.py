from knowledge_assistant.retrieval.fusion import reciprocal_rank_fusion


def test_items_found_by_several_rankings_come_first() -> None:
    vector = ["a", "b", "c"]
    fulltext = ["c", "d", "a"]

    assert reciprocal_rank_fusion([vector, fulltext]) == ["a", "c", "b", "d"]


def test_empty_rankings_are_ignored() -> None:
    assert reciprocal_rank_fusion([[], ["x"]]) == ["x"]
