"""Render backend payloads as text a model can cite from.

Two rules run through everything here:

1. Provenance on every fact. A session hit names the meeting, its date,
   client/project and timestamp range; a document hit names the file and
   its client. Without that, Claude can quote the archive but can't
   attribute the quote.

2. An empty result is stated, never implied. Every renderer emits an
   explicit "No ... matched" line. Blank output is indistinguishable
   from a failed call, and this repo has shipped that bug before.

Truncation is always announced inline, with the omitted amount, so the
model knows it is looking at part of a document and can ask for more.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .models import DocumentHit, SearchHit, SessionHit, UnknownHit

#: Per-hit snippet cap. Chunks out of the index run ~1-2k chars; this
#: keeps a 10-hit search well under ~10k chars of context.
SNIPPET_CHARS = 900
#: Transcript cap for get_meeting(part="transcript"). A full transcript
#: can be 36 KB+; the brief calls that out explicitly.
TRANSCRIPT_CHARS = 12_000
#: Cap for the shorter derived parts (summary / action items / ...).
PART_CHARS = 8_000


def truncate(text: str, limit: int, *, label: str = "characters") -> str:
    """Cut to `limit`, appending an explicit, countable notice."""
    text = text or ""
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return (
        text[:limit].rstrip()
        + f"\n\n[TRUNCATED by the MCP server: showing the first {limit:,} of "
          f"{len(text):,} {label}; {omitted:,} omitted.]"
    )


def fmt_time(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_date(iso: str) -> str:
    """ISO timestamp -> 'YYYY-MM-DD HH:MM'. Unparseable input passes through."""
    if not iso:
        return "date unknown"
    try:
        return datetime.fromisoformat(iso).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return iso


def _scope(client: str, project: str = "") -> str:
    parts = [p for p in (client, project) if p]
    return " / ".join(parts) if parts else "unassigned"


# ── search ──────────────────────────────────────────────────────────

def render_search_results(
    hits: Sequence[SearchHit],
    *,
    query: str,
    client: Optional[str] = None,
    project: Optional[str] = None,
) -> str:
    scope_bits = []
    if client:
        scope_bits.append(f"client={client}")
    if project:
        scope_bits.append(f"project={project}")
    scope = f" (filtered: {', '.join(scope_bits)})" if scope_bits else ""

    sessions = [h for h in hits if isinstance(h, SessionHit)]
    documents = [h for h in hits if isinstance(h, DocumentHit)]
    unknown = [h for h in hits if isinstance(h, UnknownHit)]

    header = (
        f"Semantic search for {query!r}{scope}\n"
        f"{len(hits)} result(s): {len(sessions)} from meeting transcripts, "
        f"{len(documents)} from Knowledge Folder documents"
        + (f", {len(unknown)} unrecognised" if unknown else "")
        + "."
    )

    if not hits:
        return (
            header
            + "\n\nNo indexed content matched this query. This is an empty "
              "result, not an error — the backend answered normally. If you "
              "expected hits, check list_clients (a Knowledge Folder may not "
              "be indexed) or widen/reword the query."
        )

    lines: List[str] = [header, ""]
    for i, hit in enumerate(hits, 1):
        lines.append(_render_hit(i, hit))
        lines.append("")
    return "\n".join(lines).rstrip()


def _render_hit(index: int, hit: SearchHit) -> str:
    if isinstance(hit, SessionHit):
        return (
            f"[{index}] MEETING — {hit.display_name or '(untitled meeting)'}\n"
            f"    date: {fmt_date(hit.started_at)}    "
            f"client/project: {_scope(hit.client, hit.project)}\n"
            f"    session_id: {hit.session_id}    "
            f"at {fmt_time(hit.start_s)}-{fmt_time(hit.end_s)}    "
            f"similarity: {hit.similarity:.3f}\n"
            f"    excerpt: {truncate(hit.text, SNIPPET_CHARS)}\n"
            f"    (cite as: \"{hit.display_name or 'meeting'}\", "
            f"{fmt_date(hit.started_at)}; full text via "
            f"get_meeting('{hit.session_id}'))"
        )
    if isinstance(hit, DocumentHit):
        return (
            f"[{index}] DOCUMENT — {hit.doc_name or '(unnamed file)'}\n"
            f"    client: {hit.client or 'unassigned'}    "
            f"similarity: {hit.similarity:.3f}\n"
            f"    path: {hit.doc_path or '(unknown)'}\n"
            f"    excerpt: {truncate(hit.text, SNIPPET_CHARS)}\n"
            f"    (this is a Knowledge Folder document, NOT a meeting — it "
            f"has no session_id and cannot be passed to get_meeting; cite it "
            f"by filename)"
        )
    return (
        f"[{index}] UNRECOGNISED RESULT SHAPE — the backend returned a hit "
        f"this server could not classify as a meeting or a document. Raw "
        f"keys: {sorted(hit.raw.keys()) if hit.raw else '(none)'}. Reporting "
        f"it rather than dropping it."
    )


# ── Q&A ─────────────────────────────────────────────────────────────

def render_answer(
    answer: str,
    sources: Sequence[SearchHit],
    *,
    question: str,
    client: Optional[str] = None,
    error: str = "",
) -> str:
    scope = f" (client={client})" if client else ""
    parts: List[str] = [f"Question{scope}: {question}", ""]

    if answer.strip():
        parts.append("Answer from the Meeting Recorder knowledge base:")
        parts.append(truncate(answer, PART_CHARS))
    else:
        parts.append(
            "The knowledge base returned no answer text." if not error else
            "The knowledge base returned no answer text before failing.")
    parts.append("")

    if sources:
        parts.append(f"Sources used ({len(sources)}):")
        for i, hit in enumerate(sources, 1):
            parts.append("  " + _render_source_line(i, hit))
    else:
        parts.append(
            "Sources used (0): the backend retrieved no matching material, "
            "so any answer above is not grounded in the archive.")

    if error:
        parts += [
            "",
            f"WARNING — the answer stream failed partway through: {error}. "
            "The text above, if any, is incomplete. Re-run the question.",
        ]
    return "\n".join(parts)


def _render_source_line(index: int, hit: SearchHit) -> str:
    if isinstance(hit, SessionHit):
        return (
            f"[{index}] MEETING \"{hit.display_name or '(untitled)'}\" "
            f"({fmt_date(hit.started_at)}, {_scope(hit.client, hit.project)}) "
            f"at {fmt_time(hit.start_s)}-{fmt_time(hit.end_s)} "
            f"— session_id: {hit.session_id}"
        )
    if isinstance(hit, DocumentHit):
        return (
            f"[{index}] DOCUMENT \"{hit.doc_name or '(unnamed)'}\" "
            f"(client: {hit.client or 'unassigned'}) — {hit.doc_path or ''}"
        )
    return f"[{index}] UNRECOGNISED SOURCE SHAPE: {sorted(hit.raw.keys())}"


# ── clients ─────────────────────────────────────────────────────────

def render_clients(rows: Sequence[Dict[str, Any]], index: Dict[str, Any]) -> str:
    if not rows:
        return (
            "No clients are configured in Meeting Recorder. This is an empty "
            "result, not an error. Clients are created by tagging a session "
            "with a client name, or from Settings -> Clients in the app."
        )

    lines = [f"{len(rows)} client(s) configured.", ""]
    for row in rows:
        name = row.get("client") or "(unnamed)"
        display = row.get("display_name") or name
        title = f"{display}" + (f"  [key: {name}]" if display != name else "")
        lines.append(f"- {title}")
        # Portal identity first: it is what lets an assistant holding
        # the portal's tools too act on this row rather than just read
        # it. See docs/mcp-tool-spec.md §3.
        if "portal" in row:
            lines.append(f"    {portal_id_line(row['portal'], display)}")
        lines.append(
            f"    designated (export) folder: "
            f"{row.get('export_folder') or '(not set)'}")
        kf = row.get("knowledge_folder") or ""
        lines.append(f"    knowledge folder: {kf or '(not set)'}")
        if row.get("knowledge_error"):
            lines.append(
                f"    knowledge status: UNAVAILABLE — {row['knowledge_error']}")
        elif kf:
            reachable = ("yes" if row.get("folder_present")
                         else "NO — the path is missing or on a "
                              "disconnected/unsynced drive")
            lines.append(f"    folder reachable: {reachable}")
            indexed = row.get("indexed_documents", 0)
            lines.append(
                f"    indexed documents: {indexed}"
                f"    chunks: {row.get('total_chunks', 0)}")
            # "0 indexed" and "the folder is empty" are different facts,
            # and reporting them identically is what let an assistant
            # tell a user their clients had no documents while the
            # folders held months of SOWs. Indexing runs when the folder
            # is set and never again, so this gap is the normal state
            # rather than an exception.
            present = row.get("files_indexable")
            unindexed = row.get("unindexed_documents") or 0
            if present is not None and present > 0 and indexed == 0:
                lines.append(
                    f"    NOT INDEXED: {present} readable document(s) are in "
                    "this folder and none of them are indexed. They cannot "
                    "be searched or cited until the user reindexes this "
                    "client from the app's Clients tab. Say so rather than "
                    "reporting that the client has no documents.")
            elif unindexed > 0:
                lines.append(
                    f"    {unindexed} document(s) added since the last index "
                    "are not searchable yet.")
            if row.get("double_indexing_risk"):
                lines.append(
                    "    WARNING: this client's knowledge folder is the same "
                    "as (or inside) its designated export folder, so exported "
                    "transcripts are indexed twice — once as meetings, once "
                    "as documents. Searches will return near-duplicates.")
        else:
            lines.append(
                "    indexed documents: 0 (no knowledge folder configured)")
        lines.append("")

    if index:
        lines.append(
            f"Semantic index: {index.get('indexed_sessions', 0)} of "
            f"{index.get('total_sessions', 0)} sessions embedded"
            + (f", model {index.get('model_id')}" if index.get("model_id") else "")
            + ("" if index.get("available", True)
               else " — INDEX UNAVAILABLE (sentence-transformers not "
                    "installed in the app's backend, so semantic search and "
                    "Q&A will return nothing)")
            + "."
        )
    return "\n".join(lines).rstrip()


# ── sessions ────────────────────────────────────────────────────────

def render_session_list(
    rows: Sequence[Dict[str, Any]],
    *,
    client: Optional[str] = None,
    project: Optional[str] = None,
    limit: int,
    total_before_limit: int,
) -> str:
    scope_bits = []
    if client:
        scope_bits.append(f"client={client}")
    if project:
        scope_bits.append(f"project={project}")
    scope = f" (filtered: {', '.join(scope_bits)})" if scope_bits else ""

    if not rows:
        return (
            f"No sessions matched{scope}. This is an empty result, not an "
            f"error — the backend answered normally. A project filter "
            f"is matched exactly; list_clients has the client names."
        )

    header = f"{len(rows)} session(s){scope}, newest first"
    if total_before_limit > len(rows):
        header += f" (showing {len(rows)} of {total_before_limit}; limit={limit})"
    lines = [header + ".", ""]
    for row in rows:
        lines.append(_render_session_row(row))
    return "\n".join(lines).rstrip()


def _render_session_row(row: Dict[str, Any]) -> str:
    """One session summary. Keys come from
    backend/services/session_service.py::_build_summary."""
    duration = row.get("duration_s") or 0
    # Which parts get_meeting can actually return for this session.
    # Saying so up front stops the model burning a call on an
    # extraction that was never run.
    have = [
        label for key, label in (
            ("has_transcript", "transcript"),
            ("has_summary", "summary"),
            ("has_action_items", "action_items"),
            ("has_decisions", "decisions"),
            ("has_requirements", "requirements"),
        ) if row.get(key)
    ]
    warnings = []
    if row.get("audio_integrity_warning"):
        warnings.append(f"audio integrity: {row['audio_integrity_warning']}")
    if row.get("processing_error"):
        warnings.append(f"processing failed: {row['processing_error']}")
    warn_line = f"\n    WARNING — {'; '.join(warnings)}" if warnings else ""
    return (
        f"- {row.get('display_name') or '(untitled)'}\n"
        f"    session_id: {row.get('session_id') or '(missing)'}\n"
        f"    started: {fmt_date(row.get('started_at') or '')}    "
        f"duration: {fmt_time(duration)}    "
        f"client/project: "
        f"{_scope(row.get('client') or '', row.get('project') or '')}\n"
        f"    available parts: {', '.join(have) if have else '(none — unprocessed)'}"
        f"{warn_line}\n"
    )


#: get_meeting parts -> (session JSON key, human label).
SESSION_PARTS: Dict[str, str] = {
    "transcript": "Transcript",
    "summary": "Summary",
    "action_items": "Action items",
    "decisions": "Decisions",
    "requirements": "Requirements",
    "metadata": "Metadata",
}


def render_session_part(session: Dict[str, Any], part: str) -> str:
    session_id = session.get("session_id") or "(unknown)"
    head = (
        f"Meeting: {session.get('display_name') or '(untitled)'}\n"
        f"session_id: {session_id}\n"
        f"date: {fmt_date(session.get('started_at') or '')}\n"
        f"client/project: "
        f"{_scope(session.get('client') or '', session.get('project') or '')}\n"
        f"part: {part}\n"
    )

    if part == "metadata":
        return head + "\n" + _render_metadata(session)

    if part == "transcript":
        body = _render_transcript(session)
        if not body:
            return head + (
                "\nNo transcript on this session. This is an empty field, "
                "not a failed call — the session record loaded fine but has "
                "no segments yet (still recording, or never processed)."
            )
        return head + "\n" + truncate(body, TRANSCRIPT_CHARS)

    value = session.get(part)
    text = (value or "").strip() if isinstance(value, str) else ""
    if not text:
        return head + (
            f"\nThis session has no {SESSION_PARTS.get(part, part)} content. "
            f"This is an empty field, not a failed call — the session loaded "
            f"but that extraction hasn't been run (process the session in the "
            f"app to generate it)."
        )
    return head + "\n" + truncate(text, PART_CHARS)


def _speaker_names(session: Dict[str, Any]) -> Dict[str, str]:
    names: Dict[str, str] = {}
    speakers = session.get("speakers")
    if isinstance(speakers, dict):
        for sid, data in speakers.items():
            if isinstance(data, dict):
                names[sid] = data.get("display_name") or sid
            else:
                names[sid] = str(data)
    elif isinstance(speakers, list):
        for entry in speakers:
            if isinstance(entry, dict):
                sid = entry.get("speaker_id") or entry.get("id") or ""
                if sid:
                    names[sid] = entry.get("display_name") or sid
    return names


def _render_transcript(session: Dict[str, Any]) -> str:
    segments = session.get("segments")
    if not isinstance(segments, list) or not segments:
        return ""
    names = _speaker_names(session)
    lines: List[str] = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        sid = seg.get("speaker_id") or ""
        who = names.get(sid, sid or "Unknown")
        lines.append(
            f"[{fmt_time(seg.get('start') or 0)} -> "
            f"{fmt_time(seg.get('end') or 0)}] {who}: {seg.get('text') or ''}")
    return "\n".join(lines)


def _render_metadata(session: Dict[str, Any]) -> str:
    segments = session.get("segments")
    seg_count = len(segments) if isinstance(segments, list) else 0
    names = _speaker_names(session)
    available = [
        label for key, label in SESSION_PARTS.items()
        if key not in ("metadata", "transcript")
        and isinstance(session.get(key), str) and session[key].strip()
    ]
    if seg_count:
        available.insert(0, "Transcript")
    attendees = session.get("attendees")
    lines = [
        f"ended: {fmt_date(session.get('ended_at') or '')}",
        f"template: {session.get('template') or '(none)'}",
        f"transcript segments: {seg_count}",
        # Ordered by speaker id, not alphabetically: SPEAKER_00 is the
        # label the transcript uses and roughly who spoke first, so
        # this list lines up with the transcript a model may also be
        # reading. Alphabetical order carried no meaning.
        f"speakers: {', '.join(v for _, v in sorted(names.items())) or '(none identified)'}",
        f"attendees: "
        f"{', '.join(attendees) if isinstance(attendees, list) and attendees else '(none recorded)'}",
        f"populated parts: {', '.join(available) if available else '(none — session is unprocessed)'}",
    ]
    if session.get("audio_integrity_warning"):
        lines.append(
            f"AUDIO INTEGRITY WARNING: {session['audio_integrity_warning']} "
            f"— the recording may be incomplete, so treat the transcript as "
            f"partial.")
    if session.get("notes"):
        lines.append("")
        lines.append("user notes:")
        lines.append(truncate(str(session["notes"]), 2000))
    return "\n".join(lines)


def bullet_list(items: Iterable[str]) -> str:
    return "\n".join(f"  - {i}" for i in items)


def render_open_commitments(
    rows: Sequence[Dict[str, Any]],
    *,
    client: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
    total_before_limit: int = 0,
) -> str:
    """Render the open-commitment list as a TRIAGE view.

    Ordering and the header both exist for the same reason: a model
    handed N items in arbitrary order summarises them, while a model
    told "14 overdue, oldest first" helps clear them. Overdue rises to
    the top, oldest due date first; everything else follows.

    Each row carries owner, due date, client and session_id because
    those are exactly what an assistant needs to draft the chase — who
    to address, what to reference, and which meeting to cite.
    """
    scope = []
    if client:
        scope.append(f"client={client}")
    if status:
        scope.append(f"status={status}")
    scope_note = f" ({', '.join(scope)})" if scope else ""

    if not rows:
        return (
            f"No open commitments{scope_note}. Nothing is outstanding for "
            f"this filter — this is an empty result, not a failure to read "
            f"the archive."
        )

    def _overdue(r: Dict[str, Any]) -> bool:
        return bool(r.get("is_overdue")) or (r.get("status") or "") == "overdue"

    def _sort_key(r: Dict[str, Any]):
        # Overdue first; within each group, soonest/oldest due first, and
        # rows with no due date last so a dateless item can never
        # displace a dated one at the top of a triage list.
        due = str(r.get("due_date_iso") or "")
        return (not _overdue(r), due == "", due)

    ordered = sorted(rows, key=_sort_key)
    overdue_n = sum(1 for r in ordered if _overdue(r))
    shown = ordered[:limit]

    total = total_before_limit or len(rows)
    head = f"{total} open commitment(s){scope_note}"
    if overdue_n:
        head += f" — {overdue_n} OVERDUE"
    if len(shown) < total:
        head += f". Showing {len(shown)} of {total}"
    head += "."

    lines = [head, ""]
    for i, r in enumerate(shown, 1):
        flag = "OVERDUE" if _overdue(r) else "open"
        # `description` is the backend's field — Commitment.to_dict() in
        # backend/services/commitments_service.py. This read "text" for
        # its whole life, which no real row has ever carried, so every
        # row came back with an owner, a due date and no commitment at
        # all. `quote` (the verbatim line) is the fallback when the
        # paraphrase is empty; the last two names are legacy tolerance
        # and cost nothing.
        text = truncate(str(
            r.get("description") or r.get("quote")
            or r.get("text") or r.get("commitment") or ""), 300)
        if not text:
            # Never render a bare "[3] OVERDUE —" with nothing after it.
            # An item we cannot describe still has to be visibly an item,
            # and the session_id below is enough to go and look.
            text = "(no description recorded — open the session to see it)"
        lines.append(f"[{i}] {flag} — {text}")
        owner = str(r.get("owner") or "").strip() or "(unassigned)"
        due = str(r.get("due_date_iso") or "").strip() or "(no due date)"
        lines.append(f"    owner: {owner}    due: {due}")
        # Same story: the service attaches the owning session's client
        # and project as `session_client` / `session_project`. A
        # Commitment itself carries neither, so reading "client" here
        # dropped the line entirely on every real row.
        where = " / ".join(
            p for p in (str(r.get("session_client") or r.get("client") or ""),
                        str(r.get("session_project") or r.get("project") or ""))
            if p)
        if where:
            lines.append(f"    client/project: {where}")
        sid = str(r.get("session_id") or "").strip()
        if sid:
            lines.append(
                f"    session_id: {sid}"
                f"{'  — ' + str(r.get('session_display_name')) if r.get('session_display_name') else ''}")
        lines.append("")
    return "\n".join(lines).rstrip()


# ── portal identity (see docs/mcp-tool-spec.md §3) ───────────────────

def _slug(text: str) -> str:
    """The recorder's binding scope slug: lowercased, non-alphanumerics
    collapsed to underscores. Mirrors scope_key() in
    backend/services/portal_push_service.py — the two must agree or a
    binding silently never matches its meetings."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", (text or "").strip().lower())


def same_client(a: str, b: str) -> bool:
    """Whether two spellings name one client, as the backend sees it."""
    return _client_key(a) == _client_key(b)


def _client_key(name: str) -> str:
    return " ".join((name or "").split()).casefold()


def portal_ids_for(bindings: Dict[str, Any], client: str,
                   project: str = "") -> Dict[str, Any]:
    """Resolve the portal identity for a client (+ optional project).

    `customerId` is the PORTAL'S PER-OPPORTUNITY PRIMARY KEY — a UUID
    minted per opportunity record and used as the DynamoDB partition
    key. It is not a company identifier. The company level is
    `parentCustomerId`, which the recorder's connection block does not
    currently carry at all (see docs/mcp-tool-spec.md §3).

    Consequences that shape this function:

    - With a project, the scope is exact and there is exactly one
      customerId. This is the case that matters.
    - Without one, a client normally spans SEVERAL bound projects, and
      their customerIds legitimately differ because each names a
      different opportunity. That is the ordinary shape, not a fault —
      so this reports the set rather than treating disagreement as an
      error, and never collapses it to one value.

    `opportunityName` is a display label from the connection block. It
    is NEVER a key: portal opportunity names are neither unique nor
    stable, and the portal's own `opportunityId` is unrelated user-typed
    CRM text. Do not join on either.
    """
    empty = {"customerId": None, "opportunityName": None, "bound": []}
    if not bindings:
        return empty
    c = _slug(client)
    if project:
        entry = bindings.get(f"{c}__{_slug(project)}") or {}
        return {
            "customerId": entry.get("customer_id") or entry.get("customerId"),
            "opportunityName": (entry.get("opportunity_name")
                                or entry.get("opportunityName")),
            "bound": [],
        }
    bound = []
    for key, e in sorted(bindings.items()):
        if not isinstance(e, dict):
            continue
        if key != c and not key.startswith(f"{c}__"):
            continue
        cid = e.get("customer_id") or e.get("customerId")
        if not cid:
            continue
        bound.append({
            "project": key[len(c) + 2:] if key.startswith(f"{c}__") else "",
            "customerId": cid,
            "opportunityName": (e.get("opportunity_name")
                                or e.get("opportunityName")),
        })
    if len(bound) == 1:
        return {"customerId": bound[0]["customerId"],
                "opportunityName": bound[0]["opportunityName"],
                "bound": bound}
    return {"customerId": None, "opportunityName": None, "bound": bound}


def portal_id_line(ids: Dict[str, Any], client: str) -> str:
    """One line naming the client AND the portal's identity for it, so a
    model holding both servers' tools does not have to infer that a
    recorder `client` and a portal `customer` are the same company.

    Emits `customerId` (the portal's key) and, where there is one,
    `opportunityName` explicitly marked as a label so nothing joins on
    it.
    """
    bound = ids.get("bound") or []
    cid = ids.get("customerId")
    if cid:
        bits = [f"customerId: {cid}"]
        name = ids.get("opportunityName")
        if name:
            bits.append(f"opportunityName: {name!r} (label, not a key)")
        return f"client/customer: {client} ({', '.join(bits)})"
    if bound:
        # The ordinary multi-opportunity client. Each bound project is a
        # different portal record with its own customerId, so there is no
        # single right answer — list them and say how to pick one, rather
        # than choosing for the caller.
        listed = "; ".join(
            f"{b['project'] or '(no project)'} -> {b['customerId']}"
            for b in bound[:6])
        more = f"; +{len(bound) - 6} more" if len(bound) > 6 else ""
        return (f"client/customer: {client} ({len(bound)} bound opportunities "
                f"— pass a project to resolve one: {listed}{more})")
    return (f"client/customer: {client} "
            f"(customerId: null — not bound to the portal)")


def render_portal_binding(bindings: Dict[str, Any], client: str,
                          project: str = "") -> str:
    """The portal identity the recorder holds for a scope.

    Exists so an assistant holding both servers' tools can cross the
    boundary on an ID instead of guessing from a name. Portal
    opportunity names are neither unique nor stable, and a wrong guess
    files work against the wrong opportunity — which has happened.
    """
    c = _slug(client)
    scopes = {k: e for k, e in sorted(bindings.items())
              if isinstance(e, dict)
              and (k == c or k.startswith(f"{c}__"))}
    if project:
        key = f"{c}__{_slug(project)}"
        scopes = {key: scopes[key]} if key in scopes else {}

    if not scopes:
        where = f"{client} / {project}" if project else client
        return (f"{where} is NOT BOUND to a portal opportunity. This is an "
                f"empty result, not a failure to read: bind it from the "
                f"Clients tab by pasting the portal's connection block.")

    lines = [f"Portal binding(s) for {client}"
             + (f" / {project}" if project else "") + ":", ""]
    for key, e in scopes.items():
        proj = key[len(c) + 2:] if key.startswith(f"{c}__") else "(no project)"
        cid = e.get("customer_id") or e.get("customerId") or "(none)"
        name = e.get("opportunity_name") or e.get("opportunityName") or ""
        parent = e.get("parent_customer_id") or e.get("parentCustomerId")
        is_parent = bool(e.get("is_parent_company") or e.get("isParentCompany"))
        lines.append(f"- project: {proj}")
        lines.append(f"    customerId: {cid}")
        if name:
            lines.append(f"    opportunityName: {name!r}  (display label, never a key)")
        if parent:
            lines.append(f"    parentCustomerId: {parent}")
        if is_parent:
            # The mis-paste this field exists to expose. Say what it
            # means for the caller, not just that the flag is set.
            lines.append(
                "    WARNING: this binding is a PARENT COMPANY record, not an "
                "opportunity. Anything filed against this customerId reaches "
                "the account rather than the engagement — re-bind with the "
                "opportunity's own connection block.")
        lines.append(
            f"    tokenPresent: {bool(e.get('token_present'))}"
            "  (whether the edit token is on THIS machine — bindings roam "
            "between your computers, keychains do not, so false on a roamed "
            "binding is normal, not broken)")
        lines.append("")
    return "\n".join(lines).rstrip()


def render_hub_binding(
    bindings: Dict[str, Any], client: str, project: str = ""
) -> str:
    """Render AI Context Hub binding(s) for a recorder client/project scope."""
    c = _slug(client)
    if not c.strip("_"):
        return ("A client is needed. list_clients has their names. This is "
                "not a failure to read.")
    scopes = {
        k: e for k, e in sorted(bindings.items())
        if isinstance(e, dict) and (k == c or k.startswith(f"{c}__"))
    }
    if project:
        key = f"{c}__{_slug(project)}"
        if key in scopes:
            scopes = {key: scopes[key]}
        elif c in scopes:
            scopes = {c: scopes[c]}
        else:
            scopes = {}

    conn = bindings.get("@connection")
    if isinstance(conn, dict):
        # One connection in Settings serves every client; each client's
        # meetings go to the hub project named after the client.
        # Kept by the client's name; up to 2.91 by its scope slug.
        kept = conn.get("clientProjects") or {}
        mapped = kept.get(_client_key(client)) or kept.get(c) or {}
        proj_id = mapped.get("projectId") or (
            "(none yet: created on the client's first pushed meeting)")
        lines = [
            f"AI Context Hub project for {client}"
            + (f" / {project}" if project else "") + ":",
            "",
            f"- workspaceId: {conn.get('workspaceId') or '(none)'}",
            f"- projectId: {proj_id}",
        ]
        if mapped.get("projectName"):
            lines.append(f"- projectName: {mapped['projectName']}")
        lines.append(f"- hubUrl: {conn.get('hubUrl') or '(none)'}")
        if conn.get("enabled") is False:
            lines.append("- WARNING: the connection is switched off; nothing "
                         "is sent.")
        if conn.get("broken"):
            lines.append(
                f"- WARNING: the connection is marked broken "
                f"({conn.get('broken_reason') or 'token rejected'})."
            )
        lines.append(f"- tokenPresent: {bool(conn.get('token_present'))}")
        return "\n".join(lines)

    if not scopes:
        where = f"{client} / {project}" if project else client
        return (
            f"{where} is NOT BOUND to an AI Context Hub project, and no "
            f"Context Hub connection is set up. This is an empty result, not "
            f"a failure to read: set it up in Settings, Context Hub."
        )

    lines = [
        f"AI Context Hub binding(s) for {client}"
        + (f" / {project}" if project else "") + ":",
        "",
    ]
    for key, e in scopes.items():
        proj = key[len(c) + 2:] if key.startswith(f"{c}__") else "(client-level)"
        ws_id = e.get("workspaceId") or "(none)"
        proj_id = e.get("projectId") or "(none)"
        hub_url = e.get("hubUrl") or "(none)"
        lines.append(f"- scope: {proj}")
        lines.append(f"    workspaceId: {ws_id}")
        lines.append(f"    projectId: {proj_id}")
        lines.append(f"    hubUrl: {hub_url}")
        if e.get("enabled") is False:
            lines.append("    WARNING: this binding is switched off; nothing "
                         "is sent.")
        if e.get("broken"):
            lines.append(
                f"    WARNING: binding is marked broken ({e.get('broken_reason') or 'token rejected'})."
            )
        lines.append(f"    tokenPresent: {bool(e.get('token_present'))}")
        lines.append("")
    return "\n".join(lines).rstrip()
