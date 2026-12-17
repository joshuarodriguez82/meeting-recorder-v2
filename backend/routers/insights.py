"""Cross-meeting insights summary route (/insights/summary)."""

import asyncio
from datetime import datetime
from typing import Optional
from fastapi import HTTPException

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/insights/summary")
async def insights_summary(
    since: Optional[str] = None,
    until: Optional[str] = None,
    client: Optional[str] = None,
):
    """Cross-meeting analytics for the Insights view.

    Query params:
      - since / until: ISO 8601 datetimes bounding the window (both
        optional; absence means no bound on that end).
      - client: when set, scope time-allocation and open-loops to a
        single client. Recurring topics ignore this param and always
        return per-client buckets.

    The response shape is consumed by src/components/insights-view.tsx.
    Computation is bounded by the number of session JSONs on disk
    (sub-1k for the foreseeable future), so we keep this synchronous —
    no caching, no warmup.
    """
    svc = srv().svc
    svc.load_settings()
    if not svc.insights_svc:
        raise HTTPException(status_code=503, detail="Insights service not ready")
    def _parse(s: Optional[str]) -> Optional[datetime]:
        # Session `started_at` is stored as naive local time (see
        # SessionService), so any tz-aware input from the frontend
        # (toISOString() emits a trailing 'Z') must be converted to
        # local time and stripped of tzinfo to be comparable.
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid ISO datetime: {s!r}")
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    since_dt = _parse(since)
    until_dt = _parse(until)
    return await asyncio.to_thread(
        svc.insights_svc.summary,
        since_dt, until_dt, client)
