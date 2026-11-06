from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant.spaces import router


async def test_related_documents_do_not_expand_the_requested_documents_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current, other = str(ObjectId()), str(ObjectId())
    published = AsyncMock(side_effect=[[current], [current, other]])
    monkeypatch.setattr(router, "published_ids", published)
    monkeypatch.setattr(router, "public_entities", AsyncMock(side_effect=lambda found, _: found))
    node = {
        "id": "entity",
        "name": "Manager",
        "type": "role",
        "document_ids": [current],
        "degree": 1,
    }

    async def rows(query: str, **params: object) -> list[dict]:
        if query == router.OVERVIEW_QUERY:
            assert params["published_ids"] == [current]
            return [node]
        if query == router.DOCUMENT_NAMES_QUERY:
            return [{"id": current, "filename": "Current.pdf"}]
        if query == router.RELATED_DOCUMENTS_QUERY:
            assert params == {"document_id": current, "published_ids": [current, other]}
            return [{"id": other, "filename": "Related.pdf", "shared_entities": 1}]
        return []

    monkeypatch.setattr(router, "rows", rows)
    result = await router.space_graph("finance", None, 80, None, 1, current)
    assert result["nodes"] == [node]
    assert result["documents"] == [{"id": current, "filename": "Current.pdf"}]
    assert result["related_documents"] == [
        {"id": other, "filename": "Related.pdf", "shared_entities": 1}
    ]
