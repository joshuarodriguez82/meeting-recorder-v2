"""
Calendar endpoints (/calendar/today, /upcoming, /available, /meeting-
detail).
"""

import asyncio
import sys
from fastapi import HTTPException
from services import calendar_feed

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/calendar/today")
async def get_calendar_today():
    """Today's meetings (date-based, doesn't cross midnight).

    Gated on `calendar_source`: "extension" and "off" skip the local
    calendar (Outlook COM / EventKit) call entirely — see
    config/settings.py's calendar_source docstring for why (a stray
    Outlook COM touch re-triggers a Microsoft sign-in prompt on some
    tenants). services/calendar_service.py enforces the same gate
    internally as the catch-all for every caller; this check just keeps
    this endpoint from making the call at all when it would be a no-op.
    """
    _calendar_source = srv()._calendar_source
    _serialize_meetings = srv()._serialize_meetings
    get_todays_meetings = srv().get_todays_meetings
    logger = srv().logger
    svc = srv().svc
    try:
        svc.load_settings()
        if _calendar_source() in ("extension", "off"):
            return []
        meetings = await asyncio.to_thread(get_todays_meetings)
        return _serialize_meetings(meetings)
    except Exception as e:
        logger.exception("Calendar fetch failed")
        raise HTTPException(status_code=500, detail=str(e))


@routes.get("/calendar/upcoming")
async def get_calendar_upcoming(hours: int = 168, refresh: bool = False):
    """
    Meetings from now through N hours ahead.
    Default 168h (7 days) — bumped from 36h because the narrower window
    left the panel empty late-Friday and all weekend, which looks broken
    even though nothing's wrong.
    Pass refresh=true to bypass the 5-minute cache (triggered by the
    Refresh button in the UI when the user added a meeting in Outlook
    and needs it reflected immediately).

    Wrapped in an asyncio timeout so a truly hung Outlook COM call never
    leaves the frontend with a dead fetch. The cap was 15s, but a user
    with many shared/resource Exchange calendars sees first-fetch times
    of ~30s+ — so every cold start timed out to an empty list and the
    panel looked permanently broken until a manual Refresh. 45s clears
    the realistic slow case while still bounding a genuine hang. On
    timeout we still return [] (the background thread keeps going and
    populates the 5-min cache, so the next call is instant).

    TWO SOURCES since v2.22.2. The local calendar (Outlook COM /
    EventKit) stays authoritative; events the Chrome extension scraped
    out of Outlook Web are merged in on top, deduped by normalized
    subject + a ±5-minute start-time window, local copy always
    preferred (it carries attendees, body, organizer, resolved join
    link — the scrape carries none of that). Every returned meeting now
    carries a `source` field, "outlook" or "extension"; no pre-existing
    field changed name or meaning. Rationale: a meeting visible only in
    Outlook Web previously never reached this panel at all, so it could
    not be used to start a recording (field report 2026-08-11).

    CONCURRENT since field report 2026-08-14: the local fetch and the
    extension fetch used to run sequentially — a blocked/slow/prompting
    Outlook (up to the full 45s timeout above) withheld the extension
    events for the entire wait, even though they were already on disk
    and instantly available. The two fetches now run concurrently via
    `asyncio.gather`; the 45s timeout still applies to the local fetch
    only, and whichever side finishes first no longer waits on the
    other. `calendar_source` gates which side(s) run at all:
    "extension" skips the local fetch outright (never touches Outlook
    COM / EventKit), "off" skips both and returns [].

    SHARED WITH AUTO-RECORD since the extension-source fix: everything
    described above — gating, concurrency, the 45s local cap, dedup,
    naive-local timestamps — now lives in services/calendar_feed.py and
    is reached through `_merged_upcoming`, because AutoRecordService
    needs the identical answer. It used to read the LOCAL calendar
    directly, so an extension-only meeting rendered here as perfectly
    recordable while auto-record could never see it at all. Read
    calendar_feed's docstring before reintroducing any fetch/merge logic
    into this handler.
    """
    _merged_upcoming = srv()._merged_upcoming
    _serialize_meetings = srv()._serialize_meetings
    logger = srv().logger
    try:
        if refresh:
            from services.calendar_service import invalidate_calendar_cache
            invalidate_calendar_cache()
        # `_merged_upcoming` calls svc.load_settings() itself —
        # idempotent + cheap once loaded, and needed because the
        # extension-calendar store is only constructed inside it.
        return _serialize_meetings(await _merged_upcoming(hours))
    except Exception as e:
        logger.exception("Upcoming calendar fetch failed")
        raise HTTPException(status_code=500, detail=str(e))


@routes.get("/calendar/available")
async def calendar_available():
    """Whether the Record tab has a usable calendar source right now,
    which source is answering, and — when none is — why not.

    The decision lives in calendar_feed.calendar_availability so it can
    be tested without importing this module; see its comment for the
    three-times-reported field bug it fixes (`auto` merges two sources
    but this endpoint used to probe only one, so the same account read
    "Connected" on macOS and "Not connected" on Windows).

    Never probes Outlook in "extension"/"off" mode — that is the whole
    point of those modes, and `is_outlook_available` enforces it again
    underneath. The extension status is read in every mode because it
    is a cheap local file read; `calendar_availability` decides whether
    it counts.
    """
    _calendar_source = srv()._calendar_source
    is_outlook_available = srv().is_outlook_available
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    source = _calendar_source()

    status = {
        "updated_at": None, "event_count": 0, "future_event_count": 0,
        "last_import_path": None, "last_import_raw": None,
        "last_import_kept": None, "last_import_dropped": None,
        "last_import_fallback_reason": None, "last_import_at": None,
    }
    if svc.extension_calendar_svc:
        try:
            status = await asyncio.to_thread(
                svc.extension_calendar_svc.capture_status)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Extension calendar status unavailable: {e}")

    # Only pay for the COM/EventKit probe in the modes that use it.
    local_available = False
    if source in ("auto", "outlook"):
        local_available = bool(await asyncio.to_thread(is_outlook_available))

    result = calendar_feed.calendar_availability(
        source,
        local_available=local_available,
        extension=status,
        platform=sys.platform,
    )
    # Extension capture detail the Record tab's empty state renders so
    # an empty or stale capture never looks identical to a genuinely
    # free calendar (field reports 2026-08-13 / 2026-08-14). Carried in
    # every mode now, not just "extension": in "auto" the panel shows
    # extension events too, so it needs the same counts to explain them.
    result.update({
        "last_capture_at": status["updated_at"],
        "future_event_count": status["future_event_count"],
        "last_import_path": status.get("last_import_path"),
        "last_import_raw": status.get("last_import_raw"),
        "last_import_kept": status.get("last_import_kept"),
        "last_import_dropped": status.get("last_import_dropped"),
        "last_import_fallback_reason": status.get("last_import_fallback_reason"),
        "last_import_at": status.get("last_import_at"),
    })
    return result


@routes.get("/calendar/meeting-detail")
async def calendar_meeting_detail(subject: str, start: str):
    """Lazy detail for one calendar invite — agenda/body, attendees, and
    a parsed one-click join link. Fetched on demand (per meeting) so the
    bulk calendar list stays fast: pulling Outlook bodies for every
    meeting in the window would blow the 15s COM budget.

    Gated on `calendar_source` like every other entry point here —
    "extension"/"off" return the empty shape without ever calling into
    Outlook COM / EventKit."""
    _calendar_source = srv()._calendar_source
    svc = srv().svc
    svc.load_settings()
    if _calendar_source() in ("extension", "off"):
        return {"attendees": [], "body": "", "join_url": None}
    from services.calendar_service import get_meeting_detail
    return await asyncio.to_thread(get_meeting_detail, subject, start)
