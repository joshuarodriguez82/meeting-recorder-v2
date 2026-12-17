"""Engagement register, overlay, statuses and export (/engagements/*)."""

import asyncio
from fastapi import HTTPException
from pydantic import BaseModel
from services.engagement_overlay_service import KNOWN_STATUSES

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/engagements/{client}/register")
async def engagement_register(client: str, project: str = ""):
    """The engagement-level roll-up: structured records from every
    session for this client (optionally scoped to a project), deduped
    with provenance. Computed on demand from session JSONs."""
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.engagement_svc:
        raise HTTPException(status_code=400, detail="Service not ready")
    try:
        register = await asyncio.to_thread(
            svc.engagement_svc.build_register, client, project)
        # Merge the user's manual overlay (status, sponsor, milestone,
        # notes) into the auto-rolled register. Frontend gets one
        # cohesive payload — separate object so the auto-rolled fields
        # stay unambiguously distinct.
        if svc.engagement_overlay_svc:
            overlay = await asyncio.to_thread(
                svc.engagement_overlay_svc.get, client, project)
            register["overlay"] = overlay.to_dict()
        return {"ok": True, "register": register}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Engagement register build failed")
        raise HTTPException(status_code=500, detail=str(e))


class EngagementOverlayRequest(BaseModel):
    project: str = ""
    status: str = ""
    exec_sponsor: str = ""
    next_milestone: str = ""
    notes: str = ""


@routes.put("/engagements/{client}/overlay")
async def engagement_overlay_put(client: str, req: EngagementOverlayRequest):
    """Replace the user's manual overlay for an engagement scope.
    Empty strings clear the corresponding field. Always returns the
    canonical stored overlay so the UI can sync timestamps."""
    svc = srv().svc
    if not svc.engagement_overlay_svc:
        raise HTTPException(status_code=503, detail="Overlay service not initialized")
    try:
        overlay = await asyncio.to_thread(
            svc.engagement_overlay_svc.put,
            client, req.project,
            req.status, req.exec_sponsor, req.next_milestone, req.notes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "overlay": overlay.to_dict()}


@routes.get("/engagements/known-statuses")
async def engagement_known_statuses():
    """Canonical list of engagement status values. Frontend uses
    this to render the status dropdown — keeps wire format and UI
    options in sync without baking the enum into the frontend."""
    return {"statuses": KNOWN_STATUSES}


@routes.post("/engagements/{client}/export")
async def engagement_export(client: str, project: str = ""):
    """Render the engagement register to a stable .xlsx in the client's
    export folder (falls back to the recordings dir). Overwrites in
    place; human-entered Status/Notes carry forward across runs."""
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.engagement_svc:
        raise HTTPException(status_code=400, detail="Service not ready")
    try:
        from services.engagement_export_service import (
            export_register_workbook,
        )

        register = await asyncio.to_thread(
            svc.engagement_svc.build_register, client, project)

        cfg = svc.client_cfg_svc.get(client) if svc.client_cfg_svc else None
        dest_dir = (
            cfg.export_folder if cfg and cfg.export_folder
            else str(svc.session_svc.recordings_dir)
        )
        label = register.get("client") or client
        suffix = f" - {project}" if project else ""
        filename = f"{label} - Engagement Register{suffix}.xlsx"

        result = await asyncio.to_thread(
            export_register_workbook, register, dest_dir, filename)
        return {"ok": True, **result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Engagement export failed")
        raise HTTPException(status_code=500, detail=str(e))
