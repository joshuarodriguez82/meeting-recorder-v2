"""Meeting prep brief generation (/prep-brief, /prep-brief/from-meeting)."""

import asyncio
from datetime import datetime
from fastapi import HTTPException
from pydantic import BaseModel
from services.prep_brief_context import MAX_CONTEXT_SESSIONS as _PREP_MAX_SESSIONS, MAX_FALLBACK_SESSIONS as _PREP_MAX_FALLBACK_SESSIONS, format_document_context as _prep_format_documents, referenced_documents as _prep_referenced_documents, retrieve_for_brief as _prep_retrieve_documents

from routers import RouteTable, srv
from utils.client_names import same_client

routes = RouteTable()


class PrepBriefRequest(BaseModel):
    subject: str
    client: str = ""
    project: str = ""
    # Free-text from the user — pasted exec ask, agenda notes, recent
    # email thread, anything the meeting history wouldn't capture.
    # Optional; older clients omit it and the brief behaves exactly as
    # before.
    user_context: str = ""


class PrepBriefFromMeetingRequest(BaseModel):
    """Body for the click-from-calendar-tile prep-brief flow.

    The frontend resolves client/project from attendee email domains
    (mirroring the existing useMeeting() auto-tag logic) before calling
    this endpoint, so we get them as direct fields rather than having
    to recompute. attendees + scheduled_start_iso are kept so the
    Claude prompt can name the meeting and the people in the room
    explicitly — that nudges the brief toward person-specific
    context."""
    subject: str
    attendees: list[str] = []
    scheduled_start_iso: str = ""
    scheduled_end_iso: str = ""
    client: str = ""
    project: str = ""
    # The invite body/agenda, when the user opened the meeting's
    # detail. Optional — older callers / meetings without a body just
    # omit it and the brief behaves exactly as before.
    body: str = ""
    # Free-text from the user — see PrepBriefRequest. Allows the SA to
    # feed authoritative context the calendar invite and meeting history
    # can't capture.
    user_context: str = ""


async def _hub_notes(client: str, project: str, subject: str) -> str:
    """What the Context Hub has about the client, as a part of the prior
    notes. Enough for a brief by itself: a client can be known there
    before the first meeting recorded here."""
    from core.copilot_context import frame_hub_context
    context = await asyncio.to_thread(
        srv()._hub_context, client, project, subject or "")
    return frame_hub_context(
        context, max_chars=0,
        heading="### Project context from AI Context Hub")


@routes.post("/prep-brief/from-meeting")
async def prep_brief_from_meeting(req: PrepBriefFromMeetingRequest):
    """Generate a meeting-specific prep brief for a calendar entry.

    Context comes from two independent sources, budgeted separately
    (see services/prep_brief_context.py): the most recent sessions in
    scope, and semantically-retrieved excerpts from this client's
    Knowledge Folder. Documents never come out of the session budget —
    recent calls stay the spine of the brief.

    Returns:
        {
          "markdown": str,            # The brief itself (markdown body)
          "referenced_sessions": [    # Sessions Claude COULD cite —
            {"session_id", "display_name", "started_at"},  # frontend
            ...                       # uses these to render
          ],                          # click-to-jump on the [id]
          "referenced_documents": [   # Knowledge-Folder documents
            {"doc_name", "doc_path",  # Claude COULD cite, as
             "chunk_count",           # [DOC: <doc_name>]. Empty list
             "similarity"},           # when the client has no
            ...                       # Knowledge Folder — which reads
          ],                          # identically to the old shape.
          "related_count": int,       # citations.
          "document_count": int,      # distinct documents referenced.
          "identified_client": str,   # echoed back so the modal can
          "identified_project": str,  # show the resolved scope.
          "last_meeting_at": str|null # ISO of the most recent prior
        }                             # session in scope (header info).
    """
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.summarizer:
        raise HTTPException(status_code=400,
                            detail=svc.no_ai())

    sessions = svc.session_svc.list_sessions()
    related = []
    for s in sessions:
        if not s.get("has_summary") and not s.get("has_transcript"):
            continue
        if req.client and not same_client(s.get("client"), req.client):
            continue
        if req.project and (s.get("project") or "") != req.project:
            continue
        related.append(s)

    # Sort by started_at desc so the brief sees the most recent context
    # first — the LLM prioritises the head of its context. Cap at
    # MAX_CONTEXT_SESSIONS (8) to keep this half of the prompt under
    # 6-8 KB, comfortably inside any provider's context limit. Document
    # retrieval below has its own separate budget and never eats into
    # this one.
    related.sort(key=lambda s: s.get("started_at") or "", reverse=True)
    related = related[:_PREP_MAX_SESSIONS]

    if not related:
        # No client-scoped material AND no project-scoped material —
        # fall back to the most recent processed sessions across the
        # entire corpus. Less precise but still gives the user
        # something actionable rather than a blank brief.
        related = [s for s in sessions
                   if s.get("has_summary")][:_PREP_MAX_FALLBACK_SESSIONS]

    # Knowledge-Folder retrieval. Gated on a resolved client: documents
    # carry a client and nothing else, so without one there is no way to
    # keep another account's SOW out of this brief — an unscoped pull
    # would be actively harmful, not merely noisy. Retrieval-only; this
    # never indexes or touches the source folder. Off-thread because
    # SearchService is CPU-bound numpy plus a sentence-transformers
    # encode. Returns [] on every failure path, so a missing folder,
    # empty index, disconnected Drive or absent embedding model all
    # land on "brief exactly as it was before".
    doc_hits = await asyncio.to_thread(
        _prep_retrieve_documents,
        svc.search_svc,
        req.client,
        req.subject,
        req.project,
        req.body or "",
        req.user_context,
    )

    hub_notes = await _hub_notes(req.client, req.project, req.subject)
    if not related and not doc_hits and not hub_notes:
        return {
            "markdown": (
                "_No prior meetings with summaries are available yet. "
                "Process a few sessions and the brief will have material "
                "to work from._"
            ),
            "referenced_sessions": [],
            "referenced_documents": [],
            "related_count": 0,
            "document_count": 0,
            "identified_client": req.client,
            "identified_project": req.project,
            "last_meeting_at": None,
        }

    # Build the prior_notes blob with session_id headers Claude can
    # cite back. The frontend's [id] regex matcher pulls these out
    # later for click-to-jump rendering.
    parts = []
    for s in related:
        sid = s.get("session_id") or ""
        date = (s.get("started_at") or "")[:10]
        title = s.get("display_name") or "Untitled meeting"
        block = [f"### [{sid}] {title}  ({date})"]
        if s.get("summary"):
            block.append(f"**Summary:**\n{s['summary']}")
        if s.get("action_items"):
            block.append(f"**Action Items:**\n{s['action_items']}")
        if s.get("decisions"):
            block.append(f"**Decisions:**\n{s['decisions']}")
        parts.append("\n\n".join(block))

    # Open commitments for this scope — the brief's "Open commitments"
    # section pulls directly from the tracker rather than relying on
    # Claude to re-derive them from action_items markdown. Cleaner +
    # more accurate, since each entry already has a verbatim quote
    # and resolved due date that survived the original extraction.
    if svc.commitments_svc:
        try:
            open_commits = await asyncio.to_thread(
                svc.commitments_svc.list_all,
                req.client or None,
                req.project or None,
                ["active"],   # awaiting + overdue
                None,
                None,
            )
        except Exception as e:
            logger.warning(f"Open-commitments lookup failed: {e}")
            open_commits = []
    else:
        open_commits = []

    if open_commits:
        commit_lines = []
        for c in open_commits[:20]:  # safety cap
            sid = c.get("session_id") or ""
            owner = c.get("owner", "") or "Unknown"
            desc = c.get("description", "") or ""
            due = c.get("due_date_iso") or "no deadline"
            overdue = " (OVERDUE)" if c.get("is_overdue") else ""
            commit_lines.append(
                f"- [{sid}] {owner}: {desc} (due {due}){overdue}"
            )
        parts.append(
            "### Open commitments still outstanding\n"
            + "\n".join(commit_lines)
        )

    if hub_notes:
        parts.append(hub_notes)

    prior_notes = "\n\n---\n\n".join(parts)
    if not prior_notes:
        # Reachable only on the new "documents but no sessions" path —
        # a client whose Knowledge Folder is indexed but who has no
        # processed meetings yet. Say so explicitly rather than handing
        # the model an empty section it might hallucinate into.
        prior_notes = "(No prior meetings with this client yet.)"

    # Friendly time string for the prompt — Claude does better with
    # natural-language dates than ISO timestamps.
    when_blob = req.scheduled_start_iso or "(time not specified)"
    if req.scheduled_start_iso:
        try:
            dt = datetime.fromisoformat(req.scheduled_start_iso)
            when_blob = dt.strftime("%A %b %d at %I:%M %p")
        except ValueError:
            pass

    try:
        markdown = await svc.summarizer.meeting_prep_brief_from_calendar(
            upcoming_subject=req.subject,
            upcoming_attendees=req.attendees,
            upcoming_when=when_blob,
            identified_client=req.client,
            identified_project=req.project,
            prior_notes=prior_notes,
            agenda=req.body or "",
            user_context=req.user_context,
            # "" when nothing was retrieved — the summarizer then emits
            # the exact prompt it emitted before documents existed.
            document_notes=_prep_format_documents(doc_hits),
            # A brief is written NOW about a meeting in the FUTURE, so
            # today is the anchor a relative reference in the prior
            # notes or the agenda resolves against.
            today_iso=datetime.now().date().isoformat(),
        )
    except Exception as e:
        logger.exception("Calendar prep brief failed")
        raise HTTPException(status_code=500, detail=str(e))

    ref_docs = _prep_referenced_documents(doc_hits)
    return {
        "markdown": markdown,
        "referenced_sessions": [
            {
                "session_id": s.get("session_id"),
                "display_name": s.get("display_name") or "Untitled meeting",
                "started_at": s.get("started_at"),
            }
            for s in related
        ],
        # Document equivalent of referenced_sessions, so the UI can show
        # which Knowledge-Folder files the brief was allowed to draw on
        # and render `[DOC: <name>]` citations as document chips rather
        # than as broken session links. Empty list when the client has
        # no indexed folder.
        "referenced_documents": ref_docs,
        "related_count": len(related),
        "document_count": len(ref_docs),
        "identified_client": req.client,
        "identified_project": req.project,
        "last_meeting_at": (related[0].get("started_at") if related else None),
    }


@routes.post("/prep-brief")
async def prep_brief(req: PrepBriefRequest):
    """Manual prep brief (Prep Brief tab): subject + optional
    client/project scope.

    Same two-source context as /prep-brief/from-meeting — recent
    in-scope sessions plus retrieved Knowledge-Folder excerpts — with a
    thinner query, since this entry point has no invite body and no
    attendees to work from (see services/prep_brief_context.py)."""
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.summarizer:
        raise HTTPException(status_code=400, detail=svc.no_ai())
    sessions = svc.session_svc.list_sessions()
    # Filter: when client+project are both set we AND them (project always
    # belongs to a client). When only one is set, filter by that alone.
    related = []
    for s in sessions:
        if not s.get("has_summary") and not s.get("has_transcript"):
            continue
        if req.client and not same_client(s.get("client"), req.client):
            continue
        if req.project and (s.get("project") or "") != req.project:
            continue
        if req.client or req.project:
            related.append(s)
    # The latest ones, and only as many as the brief reads.
    related.sort(key=lambda s: s.get("started_at") or "", reverse=True)
    related = related[:_PREP_MAX_SESSIONS]
    if not related:
        # Fallback: use the 8 most recent processed sessions
        related = [s for s in sessions
                   if s.get("has_summary")][:_PREP_MAX_SESSIONS]

    # Knowledge-Folder retrieval, keyed on the client exactly as in
    # /prep-brief/from-meeting. Deliberately NOT run for the unscoped
    # fallback: with no client there is nothing to filter documents by,
    # and pulling another account's SOW into this brief would be worse
    # than no documents at all. Never raises — [] on every failure.
    doc_hits = await asyncio.to_thread(
        _prep_retrieve_documents,
        svc.search_svc,
        req.client,
        req.subject,
        req.project,
        "",                 # no invite body on this entry point
        req.user_context,
    )

    hub_notes = await _hub_notes(req.client, req.project, req.subject)
    if not related and not doc_hits and not hub_notes:
        return {"brief": "No prior meetings with summaries found to brief from.",
                "related_count": 0,
                "referenced_documents": [],
                "document_count": 0}

    # Build context blob
    parts = []
    for s in related:
        block = [f"### {s.get('display_name', 'Meeting')} "
                 f"({(s.get('started_at') or '')[:10]})"]
        if s.get("summary"):
            block.append(f"**Summary:**\n{s['summary']}")
        if s.get("action_items"):
            block.append(f"**Action Items:**\n{s['action_items']}")
        if s.get("decisions"):
            block.append(f"**Decisions:**\n{s['decisions']}")
        parts.append("\n\n".join(block))
    if hub_notes:
        parts.append(hub_notes)
    prior_notes = "\n\n---\n\n".join(parts)
    if not prior_notes:
        prior_notes = "(No prior meetings with this client yet.)"

    ref_docs = _prep_referenced_documents(doc_hits)
    try:
        brief = await svc.summarizer.meeting_prep_brief(
            prior_notes, req.subject, user_context=req.user_context,
            # "" when nothing was retrieved — the summarizer then emits
            # the exact prompt it emitted before documents existed.
            document_notes=_prep_format_documents(doc_hits),
            # See the from-meeting endpoint: today anchors any relative
            # date the prior notes carry.
            today_iso=datetime.now().date().isoformat())
        return {"brief": brief,
                "related_count": len(related),
                "referenced_documents": ref_docs,
                "document_count": len(ref_docs)}
    except Exception as e:
        logger.exception("Prep brief failed")
        raise HTTPException(status_code=500, detail=str(e))
