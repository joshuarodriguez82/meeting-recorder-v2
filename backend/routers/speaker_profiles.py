"""
Speaker profile routes: list, rename, delete and merge the saved voice
profiles used to name speakers (/speaker-profiles, /speaker-
profiles/{profile_id}, /speaker-profiles/merge).
"""

import asyncio
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/speaker-profiles")
async def list_speaker_profiles():
    _profile_to_public_dict = srv()._profile_to_public_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.speaker_profile_svc:
        return []
    profiles = await asyncio.to_thread(svc.speaker_profile_svc.list_all)
    return [_profile_to_public_dict(p) for p in profiles]


class ProfileRenameRequest(BaseModel):
    display_name: str


@routes.patch("/speaker-profiles/{profile_id}")
async def rename_speaker_profile(profile_id: str, req: ProfileRenameRequest):
    _profile_to_public_dict = srv()._profile_to_public_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.speaker_profile_svc:
        raise HTTPException(status_code=500, detail="Profile service unavailable")
    new_name = req.display_name.strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="display_name cannot be empty")
    profile = await asyncio.to_thread(
        svc.speaker_profile_svc.rename, profile_id, new_name)
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return _profile_to_public_dict(profile)


@routes.delete("/speaker-profiles/{profile_id}")
async def delete_speaker_profile(profile_id: str):
    svc = srv().svc
    svc.load_settings()
    if not svc.speaker_profile_svc:
        raise HTTPException(status_code=500, detail="Profile service unavailable")
    ok = await asyncio.to_thread(svc.speaker_profile_svc.delete, profile_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"ok": True}


class ProfileMergeRequest(BaseModel):
    profile_ids: list[str]
    display_name: str  # name for the merged profile


@routes.post("/speaker-profiles/merge")
async def merge_speaker_profiles(req: ProfileMergeRequest):
    _profile_to_public_dict = srv()._profile_to_public_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.speaker_profile_svc:
        raise HTTPException(status_code=500, detail="Profile service unavailable")
    if len(req.profile_ids) < 2:
        raise HTTPException(
            status_code=400,
            detail="Need at least 2 profile_ids to merge")
    new_name = req.display_name.strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="display_name cannot be empty")
    merged = await asyncio.to_thread(
        svc.speaker_profile_svc.merge, req.profile_ids, new_name)
    if merged is None:
        raise HTTPException(
            status_code=404,
            detail="One or more profile_ids not found")
    return _profile_to_public_dict(merged)
