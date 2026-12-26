"""
Tagging routes: apply a client and project to sessions in bulk, and
suggest client tags for untagged sessions (/tags/apply,
/clients/suggest-tagging).
"""

from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, edit_session, srv

routes = RouteTable()


class BulkTagRequest(BaseModel):
    session_ids: list[str]
    client: Optional[str] = None
    project: Optional[str] = None


@routes.post("/tags/apply")
async def bulk_tag_sessions(req: BulkTagRequest):
    """Apply client and/or project tags to multiple sessions at once."""
    updated = 0
    for sid in req.session_ids:
        updated += await edit_session(_tag, sid, req)
    return {"updated": updated}


def _tag(sid: str, req: BulkTagRequest) -> bool:
    _auto_export_to_client = srv()._auto_export_to_client
    _queue_hub_push = srv()._queue_hub_push
    svc = srv().svc
    svc.load_settings()
    session = svc.session_svc.load_full(sid)
    if not session:
        return False
    if req.client is not None:
        session.client = req.client
        # Explicit user decision — see patch_session.
        session.client_source = None
        session.client_source_detail = None
    if req.project is not None:
        session.project = req.project
    srv()._edit_unsaved(sid, client=req.client, project=req.project)
    svc.session_svc.save(session)
    # Bulk-tagging is how a back-catalogue gets filed under a client.
    # Without this the folder stays empty no matter how many meetings
    # you tag (2026-08-07 field report).
    _auto_export_to_client(session)
    if req.client is not None or req.project is not None:
        _queue_hub_push(sid)
    return True


class SuggestTaggingRequest(BaseModel):
    client: str
    project: str = ""


@routes.post("/clients/suggest-tagging")
async def suggest_tagging(req: SuggestTaggingRequest):
    """
    Use the configured LLM to suggest which untagged sessions likely belong
    to a client. Returns [{session_id, display_name, confidence, reason}].
    """
    logger = srv().logger
    no_invented_precision = srv().no_invented_precision
    svc = srv().svc
    svc.load_settings()
    if not svc.summarizer:
        raise HTTPException(
            status_code=400,
            detail=svc.no_ai())

    all_sessions = svc.session_svc.list_sessions()
    # Candidates: sessions without the target client/project tag
    candidates = [
        s for s in all_sessions
        if s.get("client", "").strip().lower() != req.client.strip().lower()
    ]
    if not candidates:
        return {"suggestions": []}

    # Build lightweight context for Claude
    candidate_lines = []
    for s in candidates[:50]:  # cap to keep prompt small
        display = s.get("display_name", "")
        summary = (s.get("summary") or "")[:180]
        line = f"ID:{s['session_id']} | {display}"
        if summary:
            line += f" | {summary}"
        candidate_lines.append(line)

    prompt = (
        f"I have a client named '{req.client}'"
        + (f" with project '{req.project}'" if req.project else "")
        + ". Below is a list of meeting recordings that are NOT currently "
        "tagged with this client. For each one, decide if it likely belongs "
        "to this client based on its title and/or summary.\n\n"
        "Return ONLY a JSON array, no other text:\n"
        '[{"id": "ABC123", "confidence": 0.0-1.0, "reason": "short why"}]\n\n'
        "Only include items with confidence >= 0.5.\n"
        # The applicable half of the shared rule. The output is a JSON
        # array of ids drawn from a list we supplied, so IDENTIFIERS is
        # the load-bearing clause — an id the model composes rather than
        # copies silently drops a suggestion (it won't match `by_id`
        # below), and a "reason" naming a client or system nobody
        # mentioned is what makes a wrong suggestion look researched.
        + no_invented_precision()
        + "\nMeetings:\n" + "\n".join(candidate_lines)
    )

    try:
        import json
        # Route through the shared summarizer so this endpoint honours the
        # ai_provider setting (anthropic vs OpenAI-compat / Ollama / etc.).
        # The previous code built its own AsyncAnthropic and shipped the
        # request straight to api.anthropic.com regardless of provider —
        # which 404'd for any Ollama / OpenRouter user the moment they
        # clicked AI Suggest, because Anthropic doesn't host their model.
        text = (await svc.summarizer._chat(prompt, max_tokens=2048)).strip()
        # Strip code fences if any
        if text.startswith("```"):
            text = "\n".join(line for line in text.split("\n")
                              if not line.startswith("```"))
        try:
            suggestions = json.loads(text)
        except json.JSONDecodeError:
            # Extract JSON array from text if wrapped in prose
            import re
            m = re.search(r"\[[\s\S]*\]", text)
            if m:
                suggestions = json.loads(m.group())
            else:
                suggestions = []

        # Enrich with display_name
        by_id = {s["session_id"]: s for s in candidates}
        enriched = []
        for item in suggestions:
            sid = item.get("id", "")
            if sid in by_id:
                enriched.append({
                    "session_id": sid,
                    "display_name": by_id[sid].get("display_name", ""),
                    "started_at": by_id[sid].get("started_at", ""),
                    "confidence": item.get("confidence", 0),
                    "reason": item.get("reason", ""),
                })
        enriched.sort(key=lambda x: x["confidence"], reverse=True)
        return {"suggestions": enriched}
    except Exception as e:
        logger.exception("Suggest tagging failed")
        raise HTTPException(status_code=500, detail=str(e))
