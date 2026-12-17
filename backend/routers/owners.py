"""Owner alias and merge-suggestion routes (/owners/*)."""

import asyncio
from typing import Optional, List
from fastapi import HTTPException
from pydantic import BaseModel
from services.owner_service import aggregate_raw_owners, suggest_groups

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/owners/aliases")
async def list_owner_aliases():
    """Confirmed owner merges — the tier-3 groups the user has already
    accepted (or created manually). Each `members` entry is a tier-2
    normalised key (lowercase, org-suffix/punctuation stripped)."""
    _alias_to_dict = srv()._alias_to_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.owner_alias_store:
        return {"aliases": []}
    aliases = await asyncio.to_thread(svc.owner_alias_store.list_all)
    return {"aliases": [_alias_to_dict(a) for a in aliases]}


class OwnerAliasCreate(BaseModel):
    canonical: str
    members: List[str]


@routes.post("/owners/aliases")
async def create_owner_alias(req: OwnerAliasCreate):
    """Manual merge, or accepting a suggested group. `members` may be
    raw display strings or tier-2 keys — the store lowercases them, so
    the frontend can pass whatever it already has on hand."""
    _alias_to_dict = srv()._alias_to_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.owner_alias_store:
        raise HTTPException(status_code=500,
                             detail="Owner alias store unavailable")
    try:
        alias = await asyncio.to_thread(
            svc.owner_alias_store.create, req.canonical, req.members)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _alias_to_dict(alias)


class OwnerAliasUpdate(BaseModel):
    canonical: Optional[str] = None
    add_members: Optional[List[str]] = None
    remove_members: Optional[List[str]] = None


@routes.patch("/owners/aliases/{alias_id}")
async def update_owner_alias(alias_id: str, req: OwnerAliasUpdate):
    """Rename a group, merge more names into it, or split (remove) a
    member out of it — removing the last member deletes the group,
    which is how a full split back to "ungrouped" is expressed."""
    _alias_to_dict = srv()._alias_to_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.owner_alias_store:
        raise HTTPException(status_code=500,
                             detail="Owner alias store unavailable")
    alias = await asyncio.to_thread(
        svc.owner_alias_store.update, alias_id,
        req.canonical, req.add_members, req.remove_members,
    )
    if alias is None:
        return {"deleted": True, "id": alias_id}
    return _alias_to_dict(alias)


@routes.delete("/owners/aliases/{alias_id}")
async def delete_owner_alias(alias_id: str):
    """Fully ungroup — reverses create() exactly, restoring every
    member to its own unaliased (tier-2-normalised) entry."""
    svc = srv().svc
    svc.load_settings()
    if not svc.owner_alias_store:
        raise HTTPException(status_code=500,
                             detail="Owner alias store unavailable")
    deleted = await asyncio.to_thread(svc.owner_alias_store.delete, alias_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Alias not found")
    return {"ok": True}


@routes.get("/owners/suggestions")
async def get_owner_suggestions():
    """Judgement-call merge candidates (first-token match, nickname/
    prefix relationships) across every raw owner string seen in Follow
    Ups + Commitments — advisory only, never applied without the user
    accepting via POST /owners/aliases."""
    _gather_raw_owner_strings = srv()._gather_raw_owner_strings
    svc = srv().svc
    svc.load_settings()

    def _do():
        raw_strings = _gather_raw_owner_strings()
        counts, display = aggregate_raw_owners(raw_strings)
        grouped_keys = (
            svc.owner_alias_store.member_keys()
            if svc.owner_alias_store else set()
        )
        rejected = (
            svc.owner_alias_store.rejected_pairs()
            if svc.owner_alias_store else []
        )
        groups = suggest_groups(counts, display, grouped_keys, rejected)
        return {
            "groups": [
                {
                    "group_id": g.group_id,
                    "suggested_canonical": g.suggested_canonical,
                    "members": [
                        {"key": m.key, "display": m.display, "count": m.count}
                        for m in g.members
                    ],
                }
                for g in groups
            ]
        }
    return await asyncio.to_thread(_do)


class OwnerSuggestionReject(BaseModel):
    a: str
    b: str


@routes.post("/owners/suggestions/reject")
async def reject_owner_suggestion(req: OwnerSuggestionReject):
    """Dismiss a suggested pair so it stops resurfacing. Bookkeeping
    only — never groups anything, only suppresses future suggestions."""
    svc = srv().svc
    svc.load_settings()
    if not svc.owner_alias_store:
        raise HTTPException(status_code=500,
                             detail="Owner alias store unavailable")
    await asyncio.to_thread(svc.owner_alias_store.reject, req.a, req.b)
    return {"ok": True}
