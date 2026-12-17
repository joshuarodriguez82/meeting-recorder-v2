"""Morning briefing read, action updates, sign-in, and sync (/briefing/*)."""

import asyncio
from fastapi import HTTPException
from pydantic import BaseModel
from services.daily_briefing_service import BriefingUnreadableError
from services.outlook_web_scraper import OutlookAuthExpired, OutlookScraperError, OutlookScraperUnavailable, format_for_briefing_parser, open_signin_window, scrape_today_briefing_text, scrape_today_teams_text

from routers import RouteTable, srv

routes = RouteTable()


class BriefingActionUpdateRequest(BaseModel):
    done: bool


@routes.get("/briefing/today")
async def get_today_briefing():
    svc = srv().svc
    svc.load_settings()
    if not svc.daily_briefing_svc:
        raise HTTPException(status_code=503, detail="Briefing service not initialized")
    try:
        data = await asyncio.to_thread(svc.daily_briefing_svc.get, None)
    except BriefingUnreadableError as e:
        # Present-but-unreadable must NOT look like "no briefing today".
        # Returning {} here made the Today tab fall back to its
        # first-run import screen, so a transient read failure looked
        # exactly like the day's briefing had been lost.
        raise HTTPException(
            status_code=503,
            detail=f"Today's briefing is temporarily unreadable: {e}")
    return data or {}


@routes.get("/briefing/{date}")
async def get_briefing_by_date(date: str):
    svc = srv().svc
    svc.load_settings()
    if not svc.daily_briefing_svc:
        raise HTTPException(status_code=503, detail="Briefing service not initialized")
    try:
        data = await asyncio.to_thread(svc.daily_briefing_svc.get, date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BriefingUnreadableError as e:
        raise HTTPException(
            status_code=503,
            detail=f"Briefing for {date} is temporarily unreadable: {e}")
    return data or {}


@routes.patch("/briefing/{date}/actions/{action_id}")
async def patch_briefing_action(date: str, action_id: str,
                                 req: BriefingActionUpdateRequest):
    svc = srv().svc
    svc.load_settings()
    if not svc.daily_briefing_svc:
        raise HTTPException(status_code=503, detail="Briefing service not initialized")
    try:
        updated = await asyncio.to_thread(
            svc.daily_briefing_svc.set_action_status,
            date, action_id, bool(req.done))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if updated is None:
        raise HTTPException(status_code=404, detail=f"No briefing for {date}")
    return updated


@routes.post("/briefing/signin")
async def signin_to_outlook_web():
    """Open the headed Chrome window pointing at OWA's day view so the
    user can sign in (or re-MFA). Blocks until the user closes the
    window. Returns {"ok": true} on clean close."""
    _outlook_web_lock = srv()._outlook_web_lock
    svc = srv().svc
    svc.load_settings()
    if not svc.daily_briefing_svc:
        raise HTTPException(status_code=503,
                            detail="Briefing service not initialized")
    if _outlook_web_lock.locked():
        raise HTTPException(
            status_code=409,
            detail="Another sign-in or sync is already running.")
    # v2.15.0+: profile lives in USER_DATA_DIR (LOCAL-only) instead of
    # recordings_dir (often cloud-synced). Cloud-synced profile caused
    # cookie-handoff failures between the headed sign-in and the
    # subsequent headless scrape — see profile_dir_for() docstring.
    from config.settings import USER_DATA_DIR
    async with _outlook_web_lock:
        try:
            await open_signin_window(USER_DATA_DIR)
        except OutlookScraperUnavailable as e:
            raise HTTPException(status_code=503, detail=str(e))
        except OutlookScraperError as e:
            raise HTTPException(status_code=502, detail=str(e))
    return {"ok": True}


@routes.post("/briefing/sync")
async def sync_briefing_from_outlook_web():
    """Scrape OWA's day view via the persistent profile, parse the
    resulting text with the same LLM pipeline manual Import uses, and
    store as today's briefing. Returns the stored DailyBriefing JSON
    (same shape as /briefing/import).

    Status codes:
      200 → success, returns DailyBriefing
      423 LOCKED → session expired; UI prompts sign-in
      503 → Playwright / Chrome not available on this machine
      502 → scrape ran but extraction or LLM-parse failed
    """
    _outlook_web_lock = srv()._outlook_web_lock
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.daily_briefing_svc:
        raise HTTPException(status_code=503,
                            detail="Briefing service not initialized")
    summ = svc.summarizer or svc.live_summarizer
    if summ is None:
        raise HTTPException(
            status_code=400,
            detail=("No AI provider configured. Set an API key + model in "
                    "Settings before syncing the briefing."))
    if _outlook_web_lock.locked():
        raise HTTPException(
            status_code=409,
            detail="Another sign-in or sync is already running.")

    # v2.15.0+: profile is LOCAL-only at USER_DATA_DIR/web-session/.
    # See profile_dir_for() for why; v2.14.0's recordings_dir-based
    # path broke on cloud-synced volumes.
    from config.settings import USER_DATA_DIR
    async with _outlook_web_lock:
        try:
            owa_text = await scrape_today_briefing_text(USER_DATA_DIR)
        except OutlookAuthExpired as e:
            # 423 Locked is the cleanest semantic for "auth state
            # expired, you must re-sign-in before this can succeed."
            raise HTTPException(status_code=423, detail=str(e))
        except OutlookScraperUnavailable as e:
            raise HTTPException(status_code=503, detail=str(e))
        except OutlookScraperError as e:
            raise HTTPException(status_code=502, detail=str(e))
        # Teams Activity scrape runs against the SAME profile right
        # after OWA. ALL Teams failures (including auth-expired) are
        # non-fatal — the brief still publishes OWA-only. v2.15.0
        # propagated Teams' OutlookAuthExpired as a 423, assuming
        # stale cookies for Teams meant stale cookies for OWA. That
        # was wrong: Teams Web has its own OAuth dance on top of M365
        # SSO (the v2/?clientType=desktop URL bounces through
        # login.microsoftonline.com on first visit even when OWA's
        # already authenticated, and may also hit "Stay signed in?"
        # interstitials). The fix in v2.15.1 catches that here AND
        # extends open_signin_window to also visit Teams so the
        # one-time interactive dance gets handled during sign-in,
        # not silently during sync.
        try:
            teams_text = await scrape_today_teams_text(USER_DATA_DIR)
        except OutlookAuthExpired as e:
            # Distinct log level so users tailing backend.log can see
            # "Teams needs sign-in" before they're confused about
            # why Teams section is missing.
            logger.warning(
                f"Teams needs an interactive sign-in (OWA was fine); "
                f"OWA-only brief. Click Sign in to Microsoft once and "
                f"complete Teams' auth dance in the second tab. {e}")
            teams_text = ""
        except OutlookScraperUnavailable:
            logger.warning("Teams scrape unavailable; OWA-only brief.")
            teams_text = ""
        except OutlookScraperError as e:
            logger.warning(f"Teams scrape failed; OWA-only brief: {e}")
            teams_text = ""

    blob = format_for_briefing_parser(owa_text, teams_text=teams_text)
    try:
        parsed = await summ.parse_daily_briefing(blob)
    except RuntimeError as e:
        raise HTTPException(status_code=502,
                            detail=f"LLM parse failed: {e}")

    # Mark the source so the UI can show "Synced from Outlook"
    # provenance distinct from manual paste imports.
    if isinstance(parsed, dict):
        parsed["source"] = "outlook-web-sync"

    stored = await asyncio.to_thread(
        svc.daily_briefing_svc.save_parsed, parsed, blob, None)
    return stored
