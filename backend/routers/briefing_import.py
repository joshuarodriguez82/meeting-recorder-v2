"""
Morning briefing import routes (/briefing/import, /briefing/extension-
import).
"""

import asyncio
from typing import Optional, List, Dict, Any
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class BriefingImportRequest(BaseModel):
    text: str
    date: Optional[str] = None  # YYYY-MM-DD; defaults to today


@routes.post("/briefing/import")
async def import_daily_briefing(req: BriefingImportRequest):
    svc = srv().svc
    svc.load_settings()
    if not svc.daily_briefing_svc:
        raise HTTPException(status_code=503, detail="Briefing service not initialized")
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty briefing text")
    if len(text) > 50000:
        # Generous cap — a real briefing is a few KB at most; anything
        # this large is either pasted email chain or a mistake.
        raise HTTPException(status_code=400, detail="Briefing too large (>50KB)")

    # Use the MAIN summarizer (Anthropic / quality model), not the live
    # co-pilot one. Briefing parsing is a single ~2k-token call a few
    # times a day — same quality bar as post-meeting summaries — so it
    # belongs on the main provider, not the live tick model (which is
    # often a cheap Ollama / OpenRouter free-tier model picked because
    # ticks fire constantly). Fall back to live_summarizer only if the
    # user hasn't configured a main provider at all.
    summ = svc.summarizer or svc.live_summarizer
    if summ is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "No AI provider configured. Set an API key + model in "
                "Settings (or configure a Live Co-Pilot provider) "
                "before importing a briefing."
            ))
    try:
        parsed = await summ.parse_daily_briefing(text)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    stored = await asyncio.to_thread(
        svc.daily_briefing_svc.save_parsed, parsed, text, req.date)
    return stored


class ExtensionImportRequest(BaseModel):
    owa_text: Optional[str] = ""
    teams_text: Optional[str] = ""
    # v1.1 of the extension also captures the focused inbox and the
    # Teams Chat surface so the brief reflects "what's actually waiting
    # for me" — most needs_response items live in email, and Chat
    # surfaces unread DMs that the Activity feed doesn't catch.
    inbox_text: Optional[str] = ""
    chat_text: Optional[str] = ""
    date: Optional[str] = None  # YYYY-MM-DD; defaults to today
    # v1.2: structured calendar events the extension parsed CLIENT-SIDE
    # out of Outlook Web's own aria-label accessibility strings (week
    # view, current + next — see chrome-extension/background.js
    # parseMeetingLabel / extractEventsFromCandidates). No LLM on this
    # path. Each item: {subject, start, end, location?, organizer?,
    # join_url?, attendees?}. When present this is the PREFERRED source
    # for the Record tab's calendar store (see below); an un-upgraded
    # extension simply never sends it and the old owa_text -> LLM ->
    # events_from_briefing path is used exactly as before.
    calendar_events: Optional[List[Dict[str, Any]]] = None
    # Last-resort fallback text for the calendar ONLY, sent when the
    # extension's structured DOM scan found nothing (Outlook Web
    # redesign, etc). Distinct from owa_text (which is the DAY view,
    # feeds the Today-tab narrative, and is always LLM-parsed +
    # persisted as today's briefing) — calendar_text is the WEEK
    # view's raw text and, when used, is parsed WITHOUT touching the
    # saved briefing (see the calendar-only branch below).
    calendar_text: Optional[str] = ""
    # Self-reported extension version — chrome.runtime.getManifest()
    # .version, added in 1.2.0 (see chrome-extension/background.js).
    # Absent on an un-upgraded extension; recorded as such rather than
    # assumed current — see ExtensionCalendarService.
    # record_extension_version / extension_bundle_service.
    # extension_version_status.
    extension_version: Optional[str] = None
    # Counts and booleans describing what the extension's calendar
    # RESPONSE RECORDER did on this capture — whether it registered,
    # whether it installed, how many responses it saw, how many held a
    # meeting, and how many events actually gained attendees / body /
    # join URL from them. No URL, subject, attendee or body text.
    #
    # Stored so the diagnostics bundle can answer WHICH failure a
    # field-empty report is. v1.7 computed these and kept them inside
    # the extension, so an empty attendee list looked identical whether
    # the recorder never installed, saw nothing, or saw traffic it
    # could not read — three causes needing three different fixes.
    # Free-form dict rather than a model: it is opaque diagnostic
    # payload, and a schema here would reject a newer extension's extra
    # counter rather than pass it through.
    capture_diag: Optional[Dict[str, Any]] = None


@routes.post("/briefing/extension-import")
async def import_briefing_from_extension(req: ExtensionImportRequest):
    """Receives scraped OWA + Teams text from the Chrome extension,
    runs it through the same parse_daily_briefing pipeline /briefing/
    import uses, stores as today's briefing.

    The extension scrapes in the user's REAL Chrome — Microsoft's
    automation detection doesn't fire there — so the request lands
    with real, populated content. If both blobs are empty we 400; if
    only Teams is empty we publish an OWA-only brief (same fallback
    shape the v2.15.x Playwright path used).

    v1.2: also accepts `calendar_events` (structured, client-parsed —
    see ExtensionImportRequest) as a THIRD, preferred input alongside
    the four narrative text fields. A request carrying ONLY calendar
    data (the periodic calendar-refresh alarm in background.js — see
    its header comment) takes a fast path below that updates the
    Record tab's calendar store and returns WITHOUT touching today's
    saved briefing or spending an LLM call — that alarm fires every
    30 minutes and must not silently overwrite the day's real greeting
    / top_priority / needs_response with a partial calendar-only
    parse."""
    _emit_calendar_import_event = srv()._emit_calendar_import_event
    _extension_calendar_dropped_detail = srv()._extension_calendar_dropped_detail
    _extension_calendar_fallback_note = srv()._extension_calendar_fallback_note
    describe_structured_source = srv().describe_structured_source
    events_from_briefing = srv().events_from_briefing
    events_from_structured = srv().events_from_structured
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.daily_briefing_svc:
        raise HTTPException(status_code=503,
                            detail="Briefing service not initialized")

    owa_text = (req.owa_text or "").strip()
    teams_text = (req.teams_text or "").strip()
    inbox_text = (req.inbox_text or "").strip()
    chat_text = (req.chat_text or "").strip()
    calendar_events_in = [e for e in (req.calendar_events or [])
                          if isinstance(e, dict)]
    calendar_text = (req.calendar_text or "").strip()
    narrative_present = any((owa_text, teams_text, inbox_text, chat_text))

    # Record the extension's self-reported version on EVERY POST that
    # reaches here, regardless of which branch below runs or whether it
    # ultimately produces anything usable — a stale extension that
    # fails to produce anything is exactly the case this needs to catch.
    # Best-effort: must never fail the import it's piggybacking on.
    if svc.extension_calendar_svc:
        try:
            await asyncio.to_thread(
                svc.extension_calendar_svc.record_extension_version,
                req.extension_version)
            if req.capture_diag is not None:
                await asyncio.to_thread(
                    svc.extension_calendar_svc.record_capture_diag,
                    req.capture_diag)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Extension version bookkeeping failed: {e}")

    # ── Calendar-only fast path ──────────────────────────────────────
    # No narrative text at all: this is the calendar-refresh alarm, not
    # a full "Capture & Send". Update ONLY the calendar store.
    if not narrative_present and (calendar_events_in or calendar_text):
        if not svc.extension_calendar_svc:
            raise HTTPException(status_code=503,
                                detail="Calendar store not initialized")
        stats: Dict[str, Any] = {}
        fallback_reason = None
        if calendar_events_in:
            events = events_from_structured(calendar_events_in, stats=stats)
            path = "structured"
        else:
            # Structured extraction found nothing client-side — last-
            # resort LLM fallback, but scoped to events only: we parse
            # it the same way a real briefing would be parsed, then
            # discard everything except the agenda. Today's saved
            # briefing (greeting/top_priority/needs_response/fyi) is
            # never touched by this branch.
            #
            # WHY it fell back matters and is logged below: "absent"
            # (req.calendar_events was never sent — an old extension,
            # or a capture that threw before building a payload) and
            # "empty" (the extension DID run its structured scan and
            # found zero candidates this time) point at completely
            # different problems and were previously indistinguishable
            # from server-side state alone (field report chain
            # culminating 2026-08-14).
            fallback_reason = describe_structured_source(req.calendar_events)
            summ = svc.summarizer or svc.live_summarizer
            if summ is None:
                raise HTTPException(
                    status_code=400,
                    detail=("No AI provider configured. Set an API key + "
                            "model in Settings before importing a briefing."))
            try:
                parsed_fallback = await summ.parse_daily_briefing(
                    calendar_text, req.date or "")
            except RuntimeError as e:
                raise HTTPException(status_code=502,
                                    detail=f"LLM parse failed: {e}")
            events = events_from_briefing(
                parsed_fallback, req.date or parsed_fallback.get("date"),
                stats=stats)
            path = "text-fallback"

        dropped = stats.get("raw", len(events)) - stats.get("kept", len(events))
        kept = await asyncio.to_thread(
            svc.extension_calendar_svc.replace_all, events, None, {
                "path": path,
                "raw": stats.get("raw", len(events)),
                "kept": stats.get("kept", len(events)),
                "dropped": dropped,
                "fallback_reason": fallback_reason,
            })
        logger.info(
            f"Calendar-only extension capture ({path}): "
            f"{len(events)} parsed -> {len(kept)} kept")
        log_path = "structured" if path == "structured" else "briefing-fallback"
        fallback_note = f" ({_extension_calendar_fallback_note(fallback_reason)})" \
            if fallback_reason else ""
        logger.info(
            f"Extension calendar: path={log_path}{fallback_note} "
            f"raw={stats.get('raw', 0)} kept={stats.get('kept', 0)} "
            f"dropped={dropped}{_extension_calendar_dropped_detail(stats)}")
        _emit_calendar_import_event(
            log_path, stats, dropped, fallback_reason,
            req.extension_version, calendar_only=True)
        return {
            "ok": True,
            "path": path,
            "parsed_events": len(events),
            "kept_events": len(kept),
        }

    if not (narrative_present or calendar_events_in or calendar_text):
        raise HTTPException(status_code=400,
                            detail="No content sent from extension")

    # ── The calendar lands BEFORE the briefing can fail ──────────────
    #
    # Structured events are parsed CLIENT-side. They need no LLM, and
    # the fast path above already proves the backend knows that. What
    # the full-capture path did was check the LLM gate first — so a
    # Capture & Send with no API key configured, or with an LLM that
    # threw mid-parse, discarded a calendar the extension had just
    # spent ninety seconds opening panes to build (proven end to end
    # against a real extension + real backend, 2026-08-21).
    #
    # The briefing failing is not the calendar failing. Storing here
    # is idempotent with respect to everything below: the briefing
    # branch neither reads nor rewrites the calendar store.
    calendar_stored: Optional[Dict[str, Any]] = None
    if calendar_events_in and svc.extension_calendar_svc:
        cal_stats: Dict[str, Any] = {}
        cal_events = events_from_structured(calendar_events_in,
                                            stats=cal_stats)
        cal_dropped = (cal_stats.get("raw", len(cal_events))
                       - cal_stats.get("kept", len(cal_events)))
        cal_kept = await asyncio.to_thread(
            svc.extension_calendar_svc.replace_all, cal_events, None, {
                "path": "structured",
                "raw": cal_stats.get("raw", len(cal_events)),
                "kept": cal_stats.get("kept", len(cal_events)),
                "dropped": cal_dropped,
                "fallback_reason": None,
            })
        logger.info(
            f"Extension calendar (full capture): {len(cal_events)} parsed "
            f"-> {len(cal_kept)} kept")
        _emit_calendar_import_event(
            "structured", cal_stats, cal_dropped, None,
            req.extension_version, calendar_only=False)
        calendar_stored = {
            "parsed_events": len(cal_events),
            "kept_events": len(cal_kept),
        }

    summ = svc.summarizer or svc.live_summarizer
    if summ is None:
        raise HTTPException(
            status_code=400,
            detail=("No AI provider configured. Set an API key + model "
                    "in Settings before importing a briefing."))

    # Stitch all four labeled sections into one blob for the LLM.
    # v1.1 adds Inbox + Chat (was OWA + Teams only). The LLM-parse
    # prompt treats labeled sections as topic hints, so adding more
    # context here directly improves needs_response / fyi extraction.
    blob_parts = []
    if owa_text:
        blob_parts.append("=== Today's Outlook Calendar ===\n\n" + owa_text)
    if teams_text:
        blob_parts.append(
            "=== Today's Teams Activity (mentions, replies, missed calls) ===\n\n"
            + teams_text)
    if inbox_text:
        # Inbox is the highest-signal needs_response source. Email
        # threads waiting on the user are the canonical "needs response"
        # items in real work.
        blob_parts.append(
            "=== Today's Outlook Focused Inbox (emails — likely needs_response items) ===\n\n"
            + inbox_text)
    if chat_text:
        blob_parts.append(
            "=== Today's Teams Chat (active 1:1 / group conversations) ===\n\n"
            + chat_text)
    blob = "\n\n".join(blob_parts)

    if len(blob.encode("utf-8")) > 50_000:
        # Generous cap — see /briefing/import for rationale.
        raise HTTPException(status_code=400,
                            detail="Briefing too large (>50KB)")

    try:
        parsed = await summ.parse_daily_briefing(blob, req.date or "")
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=f"LLM parse failed: {e}")

    if isinstance(parsed, dict):
        parsed["source"] = "chrome-extension"

    stored = await asyncio.to_thread(
        svc.daily_briefing_svc.save_parsed, parsed, blob, req.date)

    # Second consumer of the same request: the Record tab's Upcoming
    # Meetings panel. Until v2.22.2 the extension's calendar data dead-
    # ended in the Today tab's briefing, so a meeting visible in Outlook
    # Web but absent from local Outlook (the exact case the extension
    # exists to cover — IT policy blocks COM/Graph) could never be used
    # to start a recording. We persist the structured events here and
    # /calendar/upcoming merges them with the local source (field report
    # 2026-08-11). Best-effort: a failure to persist must not fail the
    # briefing import, which is the primary purpose of this endpoint.
    #
    # v1.2: prefer the extension's own structured events (no LLM, no
    # regex-over-text-blob) whenever a manual "Capture & Send" included
    # them alongside the narrative capture. Only fall back to deriving
    # events from the LLM-parsed briefing agenda for an un-upgraded
    # extension that never sends calendar_events at all.
    ext_kept = 0
    ext_log_path = "unavailable"  # svc.extension_calendar_svc missing, or update failed
    if calendar_stored is not None:
        # Already stored above, before the briefing gate — storing the
        # same events twice is pure waste, and the pre-gate write is
        # the one that survives a briefing failure.
        ext_kept = calendar_stored["kept_events"]
        ext_log_path = "structured"
    elif svc.extension_calendar_svc:
        try:
            calendar_stats: Dict[str, Any] = {}
            fallback_reason = None
            if calendar_events_in:
                events = events_from_structured(calendar_events_in, stats=calendar_stats)
                path = "structured"
            else:
                # See the calendar-only fast path above for why "absent"
                # vs. "empty" matters — an un-upgraded extension that
                # never sends calendar_events at all vs. a current one
                # whose structured scan ran and found nothing.
                fallback_reason = describe_structured_source(req.calendar_events)
                events = events_from_briefing(
                    stored, stored.get("date"), stats=calendar_stats)
                path = "text-fallback"

            dropped = (calendar_stats.get("raw", len(events))
                      - calendar_stats.get("kept", len(events)))
            kept_list = await asyncio.to_thread(
                svc.extension_calendar_svc.replace_all, events, None, {
                    "path": path,
                    "raw": calendar_stats.get("raw", len(events)),
                    "kept": calendar_stats.get("kept", len(events)),
                    "dropped": dropped,
                    "fallback_reason": fallback_reason,
                })
            ext_kept = len(kept_list)
            ext_log_path = "structured" if path == "structured" else "briefing-fallback"
            fallback_note = (f" ({_extension_calendar_fallback_note(fallback_reason)})"
                             if fallback_reason else "")
            logger.info(
                f"Extension calendar: path={ext_log_path}{fallback_note} "
                f"raw={calendar_stats.get('raw', 0)} "
                f"kept={calendar_stats.get('kept', 0)} dropped={dropped}"
                f"{_extension_calendar_dropped_detail(calendar_stats)}")
            _emit_calendar_import_event(
                ext_log_path, calendar_stats, dropped, fallback_reason,
                req.extension_version, calendar_only=False)
        except Exception as e:  # noqa: BLE001
            logger.warning(
                f"Extension calendar store update failed ({e}); "
                f"briefing import itself succeeded.")

    logger.info(
        f"Chrome-extension import: OWA={len(owa_text)} chars, "
        f"Teams={len(teams_text)} chars, "
        f"Inbox={len(inbox_text)} chars, Chat={len(chat_text)} chars → "
        f"agenda={len(stored.get('agenda', []))}, "
        f"needs_response={len(stored.get('needs_response', []))}, "
        f"fyi={len(stored.get('fyi', []))}, "
        f"calendar_events={ext_kept}, path={ext_log_path}")
    return stored
