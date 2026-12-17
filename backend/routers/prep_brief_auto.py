"""Auto prep-brief polling and notification routes (/prep-brief/auto/*)."""

import asyncio
from fastapi import HTTPException

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/prep-brief/auto")
async def get_auto_prep_briefs():
    svc = srv().svc
    svc.load_settings()
    if not svc.prep_brief_cache_svc:
        return []
    return await asyncio.to_thread(svc.prep_brief_cache_svc.list_today)


@routes.get("/prep-brief/auto/pending")
async def get_pending_auto_prep_briefs():
    svc = srv().svc
    svc.load_settings()
    if not svc.prep_brief_cache_svc:
        return []
    return await asyncio.to_thread(svc.prep_brief_cache_svc.pending_notifications)


@routes.post("/prep-brief/auto/{key}/notified")
async def mark_auto_prep_brief_notified(key: str):
    svc = srv().svc
    svc.load_settings()
    if not svc.prep_brief_cache_svc:
        raise HTTPException(status_code=503, detail="Prep-brief cache not initialized")
    await asyncio.to_thread(svc.prep_brief_cache_svc.mark_notified, key)
    return {"ok": True}
