"""SA Tools Portal project bindings and register push (/portal/*)."""

from __future__ import annotations

import asyncio

from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv
from services.portal_push_service import (
    PortalBindingBroken,
    PortalPermanent,
    PortalTransient,
)

routes = RouteTable()


class PortalBindRequest(BaseModel):
    client: str
    project: str
    # THE way to bind: the connection block pasted verbatim as the
    # portal hands it over ({"portal","api","opportunity","customerId",
    # "editToken"}). It carries the edit token, so it gets the same
    # never-echoed treatment the token itself does.
    connection: str = ""
    # Manual fields, used only when no connection block is pasted.
    customer_id: str = ""
    opportunity_name: str = ""
    parent_name: str = ""
    # The edit token. Accepted in this request body, stored in the OS
    # keychain, and NEVER echoed back: no response, log line or error
    # from this API carries it. Paste-once — the Cognito picker flow
    # can replace this later without changing the wire format.
    edit_token: str = ""


class PortalScopeRequest(BaseModel):
    client: str
    project: str


@routes.get("/portal/bindings")
async def portal_bindings():
    """Every project→opportunity binding, tokenless by construction —
    tokens never enter the bindings JSON, so there is nothing here to
    redact."""
    svc = srv().svc
    if not svc.portal_push_svc:
        return {}
    # token_present is computed per machine, never persisted — the
    # bindings file roams between the user's machines (it lives in the
    # recordings dir); each machine's keychain does not.
    return await asyncio.to_thread(
        svc.portal_push_svc.bindings_with_token_state)


@routes.post("/portal/bind")
async def portal_bind(req: PortalBindRequest):
    svc = srv().svc
    if not svc.portal_push_svc:
        raise HTTPException(status_code=503, detail="portal service not ready")
    try:
        fields = dict(
            customer_id=req.customer_id,
            opportunity_name=req.opportunity_name,
            parent_name=req.parent_name,
            edit_token=req.edit_token,
        )
        if (req.connection or "").strip():
            from services.portal_push_service import parse_connection
            conn = parse_connection(req.connection)
            fields.update(
                customer_id=conn["customer_id"],
                edit_token=conn["edit_token"],
                api_base=conn["api_base"],
                portal_url=conn["portal_url"],
                is_parent=conn.get("is_parent", False),
                # The block's opportunity name wins unless the user
                # typed one alongside the paste.
                opportunity_name=(req.opportunity_name.strip()
                                  or conn["opportunity_name"]),
            )
        binding = await asyncio.to_thread(
            svc.portal_push_svc.bind,
            (req.client or "").strip().lower(),
            (req.project or "").strip().lower(),
            **fields,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        # Keychain refusal — the binding was NOT created; saying so
        # beats a binding that pushes tokenless forever.
        raise HTTPException(status_code=500, detail=str(e))
    return {"ok": True, "binding": binding}


@routes.post("/portal/unbind")
async def portal_unbind(req: PortalScopeRequest):
    svc = srv().svc
    if not svc.portal_push_svc:
        raise HTTPException(status_code=503, detail="portal service not ready")
    existed = await asyncio.to_thread(
        svc.portal_push_svc.unbind,
        (req.client or "").strip().lower(),
        (req.project or "").strip().lower())
    return {"ok": True, "existed": existed}


@routes.post("/portal/sync")
async def portal_sync(req: PortalScopeRequest):
    """Manual 'sync now'. Regenerates the register (which itself
    enqueues a background push via the register-written hook) and then
    pushes SYNCHRONOUSLY once so the caller gets the portal's actual
    answer — added/updated counts on success, and the specific failure
    class otherwise. Ingest is idempotent, so the background push this
    also triggers adds nothing on top."""
    svc = srv().svc
    if not (svc.portal_push_svc and svc.engagement_svc):
        raise HTTPException(status_code=503, detail="portal service not ready")
    client = (req.client or "").strip().lower()
    project = (req.project or "").strip().lower()
    try:
        register = await asyncio.to_thread(
            svc.engagement_svc.build_register, client, project)
        result = await asyncio.to_thread(
            svc.portal_push_svc.push, client, project)
    except PortalBindingBroken as e:
        raise HTTPException(status_code=409, detail=(
            f"The portal rejected this project's edit token — the binding "
            f"is marked broken and automatic pushes have stopped. Re-bind "
            f"the project to resume. ({e})"))
    except PortalPermanent as e:
        raise HTTPException(status_code=422, detail=str(e))
    except PortalTransient as e:
        raise HTTPException(status_code=502, detail=(
            f"The portal is unreachable right now; the push will retry "
            f"automatically in the background. ({e})"))
    # WHAT WE SENT, ALONGSIDE WHAT THE PORTAL DID WITH IT.
    #
    # "0 added, 0 updated" is three completely different situations
    # wearing one sentence: the register was empty and we sent nothing;
    # the portal already had exactly this and correctly no-op'd
    # (ingest is idempotent by contract); or the scope is wrong and we
    # pushed some other project's register. The user cannot act on any
    # of them without knowing which — the same "an unreadable result
    # rendered as a result that isn't there" defect this app keeps
    # paying for.
    #
    # So the response carries the register's own shape. An empty
    # register is now a statement, not a silence.
    reg = register if isinstance(register, dict) else {}
    sent = {
        "session_count": int(reg.get("session_count") or 0),
        "action_items": len(reg.get("action_items") or []),
        "decisions": len(reg.get("decisions") or []),
        "requirements": len(reg.get("requirements") or []),
        "open_questions": len(reg.get("open_questions") or []),
    }
    sent["total"] = (sent["action_items"] + sent["decisions"]
                     + sent["requirements"] + sent["open_questions"])
    return {"ok": True, "sent": sent, **(result or {})}
