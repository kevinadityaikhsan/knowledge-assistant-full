"""User groups managed by administrators."""

from fastapi import APIRouter

from knowledge_assistant.auth.deps import AdminUser, CurrentUser
from knowledge_assistant.clients.mongo import groups, users
from knowledge_assistant.shared.catalog import (
    CatalogCreate,
    CatalogId,
    CatalogUpdate,
    add_entry,
    edit_entry,
    entries,
    remove_entry,
)

router = APIRouter(tags=["groups"])


@router.get("/groups")
async def list_groups(_: CurrentUser) -> list[dict]:
    return await entries(groups)


@router.post("/groups", status_code=201)
async def create_group(body: CatalogCreate, _: AdminUser) -> dict:
    return await add_entry(groups, body)


@router.patch("/groups/{group_id}")
async def update_group(group_id: CatalogId, body: CatalogUpdate, _: AdminUser) -> dict:
    return await edit_entry(groups, group_id, body)


@router.delete("/groups/{group_id}", status_code=204)
async def delete_group(group_id: CatalogId, _: AdminUser) -> None:
    """Deletes a group without members, active or not."""
    members = await users.count_documents({"group_id": group_id}, limit=1)
    await remove_entry(groups, group_id, "Move the group's users first." if members else None)
