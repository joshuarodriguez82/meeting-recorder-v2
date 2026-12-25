"""
Commitment routes: list and update the commitments extracted from
sessions, and run commitment extraction for one session (/commitments,
/commitments/{commitment_id}, /sessions/{session_id}/extract-
commitments).
"""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/commitments")
async def list_commitments(
    client: Optional[str] = None,
    project: Optional[str] = None,
    status: Optional[str] = None,  # comma-separated: "active", "awaiting", "delivered", "dismissed", "overdue"
    owner: Optional[str] = None,
    side: Optional[str] = None,    # "internal" | "customer" | "unknown"
):
    """Aggregated commitment list across every session, with optional
    filters. status accepts a comma-separated list and supports two
    synthetic values:
      - "active"  → expands to awaiting + overdue
      - "overdue" → awaiting commitments past their due_date_iso
    """
    load_alias_index = srv().load_alias_index
    svc = srv().svc
    svc.load_settings()
    if not svc.commitments_svc:
        return {"commitments": []}
    status_list = (
        [s.strip() for s in status.split(",") if s.strip()]
        if status else None
    )
    # owner filtering resolves multi-owner strings ("Mark/Sam") and
    # confirmed aliases ("Samantha" -> "Sam") — see owner_service.py.
    alias_index = load_alias_index(svc.owner_alias_store)
    items = await asyncio.to_thread(
        svc.commitments_svc.list_all,
        client or None,
        project or None,
        status_list,
        owner or None,
        side or None,
        alias_index,
    )
    return {"commitments": items}


class CommitmentStatusUpdate(BaseModel):
    status: str        # "awaiting" | "delivered" | "dismissed"
    note: str = ""


@routes.patch("/commitments/{commitment_id}")
async def update_commitment(commitment_id: str, req: CommitmentStatusUpdate):
    """Mark a commitment delivered, dismissed, or restore to awaiting.
    Returns 404 when the commitment_id doesn't match any session's
    sidecar — usually means the underlying session was deleted while
    the user had the page open."""
    svc = srv().svc
    svc.load_settings()
    if not svc.commitments_svc:
        raise HTTPException(status_code=500,
                            detail="Commitments service unavailable")
    if req.status not in {"awaiting", "delivered", "dismissed"}:
        raise HTTPException(
            status_code=400,
            detail="status must be awaiting / delivered / dismissed")
    updated = await asyncio.to_thread(
        svc.commitments_svc.update_status,
        commitment_id, req.status, req.note,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Commitment not found")
    return updated


@routes.post("/sessions/{session_id}/extract-commitments")
async def extract_session_commitments(session_id: str):
    """Manually re-run commitment extraction over a session. Used by
    the Sessions detail dialog when the user has corrected speaker
    labels or edited segments and wants the tracker to re-mine the
    transcript with the cleaner data.

    Replaces all existing commitments for the session — re-running
    isn't meant to merge with prior output, it supersedes it."""
    extract_commitments_from_session = srv().extract_commitments_from_session
    svc = srv().svc
    svc.load_settings()
    if not svc.commitments_svc:
        raise HTTPException(status_code=500,
                            detail="Commitments service unavailable")
    if not svc.summarizer:
        raise HTTPException(status_code=400,
                            detail=svc.no_ai())
    session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    try:
        commits = await extract_commitments_from_session(
            svc.summarizer, session,
            customer_hint=session.client or "",
            notes=srv()._llm_notes(session),
            call=srv()._llm_call_with_retry,
        )
    except Exception as e:  # noqa: BLE001
        srv().logger.warning(f"Commitment extraction failed: {e}")
        raise HTTPException(
            status_code=502,
            detail=f"The commitments were not updated: {e}")
    await asyncio.to_thread(
        svc.commitments_svc.replace_session_commitments,
        session_id, commits)
    return {"ok": True, "extracted": len(commits)}
