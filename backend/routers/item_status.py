"""
Item status routes: read the done state of follow-ups and the status of
decisions across the library and for one session, and update one item
(/item-status, /sessions/{session_id}/item-status).
"""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class ItemStatusUpdate(BaseModel):
    """Patch a single follow-up or decision's status. The frontend hashes
    the parsed item text with the same normalization as
    item_status_service.compute_item_hash and sends the digest back."""
    type: str  # "follow_up" | "decision"
    item_hash: str
    done: Optional[bool] = None         # follow_up only
    status: Optional[str] = None        # decision only


@routes.get("/item-status")
async def list_all_item_status():
    """Return every session's overrides in one shot, keyed by
    session_id. The cross-session FollowUps / Decisions views call this
    once on mount so they can render check-state without per-row
    requests."""
    svc = srv().svc
    svc.load_settings()
    if not svc.item_status_svc:
        return {"sessions": {}}
    data = await asyncio.to_thread(svc.item_status_svc.list_all)
    return {"sessions": data}


@routes.get("/sessions/{session_id}/item-status")
async def get_item_status(session_id: str):
    svc = srv().svc
    svc.load_settings()
    if not svc.item_status_svc:
        return {"follow_ups": {}, "decisions": {}}
    return await asyncio.to_thread(svc.item_status_svc.get, session_id)


@routes.patch("/sessions/{session_id}/item-status")
async def patch_item_status(session_id: str, req: ItemStatusUpdate):
    VALID_DECISION_STATUSES = srv().VALID_DECISION_STATUSES
    svc = srv().svc
    svc.load_settings()
    if not svc.item_status_svc:
        raise HTTPException(status_code=500,
                            detail="Item-status service unavailable")
    if req.type == "follow_up":
        if req.done is None:
            raise HTTPException(status_code=400,
                                detail="follow_up update requires `done`")
        try:
            doc = await asyncio.to_thread(
                svc.item_status_svc.set_follow_up,
                session_id, req.item_hash, req.done,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return doc
    if req.type == "decision":
        if not req.status:
            raise HTTPException(status_code=400,
                                detail="decision update requires `status`")
        if req.status not in VALID_DECISION_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"status must be one of {sorted(VALID_DECISION_STATUSES)}")
        try:
            doc = await asyncio.to_thread(
                svc.item_status_svc.set_decision,
                session_id, req.item_hash, req.status,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return doc
    raise HTTPException(
        status_code=400, detail="type must be follow_up or decision")
