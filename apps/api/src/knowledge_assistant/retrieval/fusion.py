"""Reciprocal Rank Fusion of ranked result lists."""

RRF_K = 60


def reciprocal_rank_fusion(rankings: list[list[str]]) -> list[str]:
    """Merges ranked id lists, putting an id ranked high in several lists first."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item_id in enumerate(ranking, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (RRF_K + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)
