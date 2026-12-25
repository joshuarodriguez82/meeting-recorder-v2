"""
Co-Pilot modes, meeting types, and active selection (/copilot/*,
/settings/copilot-active).
"""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel
from config.settings import not_one_line

from routers import RouteTable, srv

routes = RouteTable()


class CoPilotPromptUpsertRequest(BaseModel):
    prompt: str


@routes.get("/copilot/modes")
async def get_copilot_modes():
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_mode_svc:
        return []
    return await asyncio.to_thread(
        lambda: [_mode_dict(m) for m in svc.copilot_mode_svc.list_all()])


@routes.put("/copilot/modes/{name}")
async def put_copilot_mode(name: str, req: CoPilotPromptUpsertRequest):
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_mode_svc:
        raise HTTPException(status_code=503, detail="Mode service not initialized")
    try:
        m = await asyncio.to_thread(svc.copilot_mode_svc.upsert, name, req.prompt)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _mode_dict(m)


@routes.delete("/copilot/modes/{name}")
async def delete_copilot_mode(name: str):
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_mode_svc:
        raise HTTPException(status_code=503, detail="Mode service not initialized")
    await asyncio.to_thread(svc.copilot_mode_svc.delete, name)
    return {"ok": True}


@routes.post("/copilot/modes/{name}/reset")
async def reset_copilot_mode(name: str):
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_mode_svc:
        raise HTTPException(status_code=503, detail="Mode service not initialized")
    m = await asyncio.to_thread(svc.copilot_mode_svc.reset, name)
    if not m:
        raise HTTPException(
            status_code=400,
            detail=f"'{name}' isn't a default mode — nothing to reset to.")
    return _mode_dict(m)


@routes.get("/copilot/meeting-types")
async def get_copilot_meeting_types():
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_meeting_type_svc:
        return []
    return await asyncio.to_thread(
        lambda: [_mode_dict(m) for m in svc.copilot_meeting_type_svc.list_all()])


@routes.put("/copilot/meeting-types/{name}")
async def put_copilot_meeting_type(name: str, req: CoPilotPromptUpsertRequest):
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_meeting_type_svc:
        raise HTTPException(status_code=503, detail="Meeting-type service not initialized")
    try:
        m = await asyncio.to_thread(
            svc.copilot_meeting_type_svc.upsert, name, req.prompt)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _mode_dict(m)


@routes.delete("/copilot/meeting-types/{name}")
async def delete_copilot_meeting_type(name: str):
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_meeting_type_svc:
        raise HTTPException(status_code=503, detail="Meeting-type service not initialized")
    await asyncio.to_thread(svc.copilot_meeting_type_svc.delete, name)
    return {"ok": True}


@routes.post("/copilot/meeting-types/{name}/reset")
async def reset_copilot_meeting_type(name: str):
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_meeting_type_svc:
        raise HTTPException(status_code=503, detail="Meeting-type service not initialized")
    m = await asyncio.to_thread(svc.copilot_meeting_type_svc.reset, name)
    if not m:
        raise HTTPException(
            status_code=400,
            detail=f"'{name}' isn't a default meeting type — nothing to reset to.")
    return _mode_dict(m)


class CoPilotActiveModeRequest(BaseModel):
    mode: Optional[str] = None
    meeting_type: Optional[str] = None


@routes.post("/settings/copilot-active")
async def set_copilot_active(req: CoPilotActiveModeRequest):
    """Update the active co-pilot mode + meeting type. Either field
    optional — pass only the one you're changing. Persists to
    config.env so the choice survives restarts."""
    svc = srv().svc
    s = svc.load_settings()
    new_mode = (req.mode or s.live_copilot_mode or "SA").strip()
    new_type = (req.meeting_type or s.live_copilot_meeting_type or "General").strip()
    if not_one_line({"mode": new_mode, "meeting_type": new_type}):
        raise HTTPException(
            status_code=400,
            detail="A Co-Pilot mode or meeting type is a single line of text.")
    svc.settings = s.saved_with(
        live_copilot_mode=new_mode, live_copilot_meeting_type=new_type)
    return {"mode": new_mode, "meeting_type": new_type}
