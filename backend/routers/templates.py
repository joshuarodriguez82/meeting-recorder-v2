"""Prompt templates: list, edit, delete and reset (/templates)."""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class TemplateDTO(BaseModel):
    name: str
    prompt: str
    is_default: bool = False
    # Only populated for defaults; null for user-created templates.
    default_prompt: Optional[str] = None


@routes.get("/templates")
async def get_templates():
    """
    Full template list with prompts. The frontend Record view + Session
    Detail use only the `name` field for the dropdown; the Settings page
    Templates editor renders the full entry.
    """
    svc = srv().svc
    svc.load_settings()
    def _do():
        return [
            {
                "name": t.name,
                "prompt": t.prompt,
                "is_default": t.is_default,
                "default_prompt": t.default_prompt,
            }
            for t in svc.template_svc.list_all()
        ]
    return await asyncio.to_thread(_do)


class TemplateUpsertRequest(BaseModel):
    prompt: str


@routes.put("/templates/{name}")
async def put_template(name: str, req: TemplateUpsertRequest):
    svc = srv().svc
    svc.load_settings()
    def _do():
        return svc.template_svc.upsert(name, req.prompt)
    try:
        t = await asyncio.to_thread(_do)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "name": t.name,
        "prompt": t.prompt,
        "is_default": t.is_default,
        "default_prompt": t.default_prompt,
    }


@routes.delete("/templates/{name}")
async def delete_template(name: str):
    svc = srv().svc
    svc.load_settings()
    await asyncio.to_thread(svc.template_svc.delete, name)
    return {"ok": True}


@routes.post("/templates/{name}/reset")
async def reset_template(name: str):
    """Restore a default template's prompt to its shipped text."""
    svc = srv().svc
    svc.load_settings()
    def _do():
        return svc.template_svc.reset(name)
    t = await asyncio.to_thread(_do)
    if not t:
        raise HTTPException(
            status_code=400,
            detail=f"'{name}' isn't a default template — nothing to reset to.",
        )
    return {
        "name": t.name,
        "prompt": t.prompt,
        "is_default": t.is_default,
        "default_prompt": t.default_prompt,
    }
