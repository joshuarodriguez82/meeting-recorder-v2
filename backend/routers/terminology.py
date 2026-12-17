"""Terminology dictionary routes (/terminology)."""

import asyncio
from typing import List, Dict
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class TerminologyUpdateRequest(BaseModel):
    terms: List[str] = []
    corrections: Dict[str, str] = {}


@routes.get("/terminology")
async def get_terminology():
    svc = srv().svc
    svc.load_settings()
    if not svc.terminology_svc:
        return {"terms": [], "corrections": {}}
    return await asyncio.to_thread(svc.terminology_svc.get_all)


@routes.put("/terminology")
async def put_terminology(req: TerminologyUpdateRequest):
    svc = srv().svc
    svc.load_settings()
    if not svc.terminology_svc:
        raise HTTPException(status_code=503, detail="Terminology service not initialized")
    return await asyncio.to_thread(
        svc.terminology_svc.set_all, req.terms, req.corrections)


@routes.post("/terminology/reset")
async def reset_terminology():
    svc = srv().svc
    svc.load_settings()
    if not svc.terminology_svc:
        raise HTTPException(status_code=503, detail="Terminology service not initialized")
    return await asyncio.to_thread(svc.terminology_svc.reset)
