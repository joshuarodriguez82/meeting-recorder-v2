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
    resolve_scope_in,
    CONNECTION_KEY,
    scope_key,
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


class HubConnectionRequest(BaseModel):
    hub_url: str = ""
    token: str = ""
    workspace_id: str = ""


@routes.get("/hub/connection")
async def hub_connection():
    """The Settings connection every client pushes through. Tokenless."""
    svc = srv().svc
    if not svc.hub_push_svc:
        return {"connected": False, "legacy_bindings": 0}
    return await asyncio.to_thread(svc.hub_push_svc.connection_status)


@routes.post("/hub/connection")
async def hub_connect(req: HubConnectionRequest):
    """Save the hub address, personal access token and (optionally) the
    personal workspace. Each client's meetings then go to the hub project
    named after the client, created on its first push."""
    svc = srv().svc
    if not svc.hub_push_svc:
        raise HTTPException(status_code=503, detail="Context Hub service not ready")
    try:
        status = await asyncio.to_thread(
            svc.hub_push_svc.connect,
            hub_url=req.hub_url,
            token=req.token,
            workspace_id=req.workspace_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"ok": True, "connection": status}


@routes.delete("/hub/connection")
async def hub_disconnect():
    svc = srv().svc
    if not svc.hub_push_svc:
        raise HTTPException(status_code=503, detail="Context Hub service not ready")
    existed = await asyncio.to_thread(svc.hub_push_svc.disconnect)
    return {"ok": True, "existed": existed}


@routes.post("/hub/sync-all")
async def hub_sync_all():
    """Queue every processed meeting that has a client, so connecting
    brings past meetings too. The push ledger sends only what the hub
    lacks, so running this twice is harmless."""
    svc = srv().svc
    hub_svc = getattr(svc, "hub_push_svc", None)
    worker = getattr(svc, "hub_push_worker", None)
    if not (hub_svc and worker and svc.session_svc):
        raise HTTPException(status_code=503, detail="Context Hub service not ready")
    status = await asyncio.to_thread(hub_svc.connection_status)
    if not (status.get("connected") and status.get("token_present")
            and status.get("enabled") and not status.get("broken")):
        raise HTTPException(
            status_code=409,
            detail="Context Hub is not connected on this computer (or the hub "
                   "rejected its token): set it up in Settings first",
        )
    rows = await asyncio.to_thread(svc.session_svc.list_sessions)
    ids = []
    skipped_no_client = 0
    for row in rows or []:
        if not row.get("has_summary"):
            continue
        if not (row.get("client") or "").strip():
            skipped_no_client += 1
            continue
        ids.append(row["session_id"])
    worker.start_run(ids)
    return {"ok": True, "queued": len(ids), "skipped_no_client": skipped_no_client}


@routes.get("/hub/progress")
async def hub_progress():
    """How far the last "Send past meetings" since the app started has got."""
    worker = getattr(srv().svc, "hub_push_worker", None)
    if worker is None:
        return {"total": 0, "sent": 0, "failed": [], "waiting": 0,
                "finished_at": None}
    return worker.progress()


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


@routes.post("/hub/sync-scope")
async def hub_sync_scope(req: HubScopeRequest):
    """Queue every processed meeting of a bound client or project for a
    push, so binding an existing project brings its past meetings too.

    The worker sends only what the hub does not already hold (see the
    push ledger in hub_push_service), so running this twice is harmless.
    """
    svc = srv().svc
    hub_svc = getattr(svc, "hub_push_svc", None)
    worker = getattr(svc, "hub_push_worker", None)
    if not (hub_svc and worker and svc.session_svc):
        raise HTTPException(status_code=503, detail="Context Hub service not ready")
    client = (req.client or "").strip().lower()
    project = (req.project or "").strip().lower()
    if not client:
        raise HTTPException(status_code=400, detail="client is required")
    if not await asyncio.to_thread(hub_svc.should_push, client, project):
        raise HTTPException(
            status_code=409,
            detail="This client or project has no working Context Hub binding on this device.",
        )
    rows = await asyncio.to_thread(svc.session_svc.list_sessions)
    # Read the bindings once; each meeting is then resolved in memory.
    bindings = await asyncio.to_thread(hub_svc.bindings)
    target = scope_key(client, project)
    queued = 0
    for row in rows or []:
        if not row.get("has_summary"):
            continue
        if (row.get("client") or "").strip().lower() != client:
            continue
        row_project = (row.get("project") or "").strip().lower()
        if project and row_project != project:
            continue
        # A client-level binding sends only meetings that no project-level
        # binding of the same client claims.
        scope, _ = resolve_scope_in(bindings, client, row_project)
        if scope not in (target, CONNECTION_KEY):
            continue
        worker.enqueue(row["session_id"])
        queued += 1
    return {"ok": True, "queued": queued}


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
