"""AI Context Hub project bindings and session push (/hub/*)."""

from __future__ import annotations

import asyncio

from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv
from services.hub_push_service import (
    HubBindingBroken,
    HubPermanent,
    HubTransient,
    parse_connection,
)

routes = RouteTable()


class HubBindRequest(BaseModel):
    client: str
    project: str = ""
    connection: str = ""
    hub_url: str = ""
    workspace_id: str = ""
    project_id: str = ""
    workspace_name: str = ""
    project_name: str = ""
    workspace_kind: str = ""
    allow_shared: bool = False
    token: str = ""


class HubScopeRequest(BaseModel):
    client: str
    project: str = ""


class HubSyncRequest(BaseModel):
    session_id: str
    force: bool = False


@routes.get("/hub/bindings")
async def hub_bindings():
    """All Context Hub project bindings, tokenless by construction."""
    svc = srv().svc
    if not svc.hub_push_svc:
        return {}
    return await asyncio.to_thread(svc.hub_push_svc.bindings_with_token_state)


@routes.post("/hub/bind")
async def hub_bind(req: HubBindRequest):
    svc = srv().svc
    if not svc.hub_push_svc:
        raise HTTPException(status_code=503, detail="Context Hub service not ready")
    try:
        fields = dict(
            hub_url=req.hub_url,
            workspace_id=req.workspace_id,
            project_id=req.project_id,
            workspace_name=req.workspace_name,
            project_name=req.project_name,
            workspace_kind=req.workspace_kind,
            allow_shared=req.allow_shared,
            token=req.token,
        )
        if (req.connection or "").strip():
            conn = parse_connection(req.connection)
            fields.update(
                hub_url=conn["hub_url"],
                workspace_id=conn["workspace_id"],
                project_id=conn["project_id"],
                workspace_kind=conn.get("workspace_kind") or req.workspace_kind,
                token=conn["token"],
            )
        binding = await asyncio.to_thread(
            svc.hub_push_svc.bind,
            (req.client or "").strip().lower(),
            (req.project or "").strip().lower(),
            **fields,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"ok": True, "binding": binding}


@routes.post("/hub/unbind")
async def hub_unbind(req: HubScopeRequest):
    svc = srv().svc
    if not svc.hub_push_svc:
        raise HTTPException(status_code=503, detail="Context Hub service not ready")
    existed = await asyncio.to_thread(
        svc.hub_push_svc.unbind,
        (req.client or "").strip().lower(),
        (req.project or "").strip().lower(),
    )
    return {"ok": True, "existed": existed}


@routes.post("/hub/sync")
async def hub_sync(req: HubSyncRequest):
    """Push one processed session's structured outcomes to AI Context Hub."""
    svc = srv().svc
    if not (svc.hub_push_svc and svc.session_svc):
        raise HTTPException(status_code=503, detail="Context Hub service not ready")
    session = await asyncio.to_thread(svc.session_svc.load_full, req.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    try:
        result = await asyncio.to_thread(
            svc.hub_push_svc.push_session, session, force=req.force
        )
    except HubBindingBroken as e:
        raise HTTPException(
            status_code=409,
            detail=(
                "Context Hub rejected the token — the binding is marked broken "
                f"and automatic pushes have stopped. Re-bind to resume. ({e})"
            ),
        )
    except HubPermanent as e:
        raise HTTPException(status_code=422, detail=str(e))
    except HubTransient as e:
        raise HTTPException(
            status_code=502,
            detail=f"Context Hub is unreachable right now; retry later. ({e})",
        )
    return {"ok": True, **(result or {})}
