"""
Retention stats/cleanup and ghost-session routes (/retention/*, /ghost-
sessions).
"""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel
from services.retention_service import cleanup as run_retention_cleanup, folder_stats

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/retention/stats")
async def retention_stats():
    svc = srv().svc
    s = svc.load_settings()
    # folder_stats walks the recordings dir (stat() per file). Off-loop
    # so a large library can't block the event loop / trip the Tauri
    # backend watchdog.
    return await asyncio.to_thread(folder_stats, s.recordings_dir)


@routes.post("/retention/cleanup")
async def retention_cleanup(processed_days: int = 7, unprocessed_days: int = 30):
    _client_export_dirs = srv()._client_export_dirs
    svc = srv().svc
    s = svc.load_settings()
    # The cleanup walks every session JSON and unlinks WAVs — seconds to
    # minutes on a big library. Running it synchronously in this async
    # handler blocked the whole event loop, so the Tauri shell's backend
    # watchdog saw the server as unresponsive, killed + respawned it, and
    # the in-flight request died as a "failed to fetch" in the UI. Run it
    # in a worker thread instead.
    return await asyncio.to_thread(
        run_retention_cleanup,
        s.recordings_dir,
        processed_days=processed_days,
        unprocessed_days=unprocessed_days,
        client_export_dirs=_client_export_dirs(),
    )


@routes.get("/ghost-sessions")
async def list_ghost_sessions():
    """List session JSONs whose audio file is missing on disk. Returned
    list is sorted oldest first so the UI can show "delete the worst
    offenders" without sorting. See ``_scan_ghost_sessions``."""
    _GHOST_AUTO_PURGE_AGE_DAYS = srv()._GHOST_AUTO_PURGE_AGE_DAYS
    _scan_ghost_sessions = srv()._scan_ghost_sessions
    svc = srv().svc
    s = svc.load_settings()
    items = await asyncio.to_thread(
        _scan_ghost_sessions, s.recordings_dir)
    return {
        "count": len(items),
        "auto_purge_age_days": _GHOST_AUTO_PURGE_AGE_DAYS,
        "items": items,
    }


class GhostSessionDeleteRequest(BaseModel):
    # Either: explicit list of session_ids the UI picked,
    # OR: a min_age_days threshold (everything older than this).
    session_ids: Optional[list[str]] = None
    min_age_days: Optional[int] = None


@routes.delete("/ghost-sessions")
async def delete_ghost_sessions(req: GhostSessionDeleteRequest):
    """Bulk-delete ghost session JSONs (and their sidecar files).
    Refuses to touch a session JSON whose audio_path EXISTS on disk —
    that would be deleting a real recording, not a ghost.

    Accepts either an explicit ``session_ids`` list (what the UI picker
    sends) or a ``min_age_days`` cutoff (the auto-purge path uses 14)."""
    _scan_ghost_sessions = srv()._scan_ghost_sessions
    logger = srv().logger
    svc = srv().svc
    s = svc.load_settings()
    candidates = await asyncio.to_thread(
        _scan_ghost_sessions, s.recordings_dir)

    if req.session_ids:
        wanted = set(req.session_ids)
        candidates = [c for c in candidates if c["session_id"] in wanted]
    elif req.min_age_days is not None:
        candidates = [
            c for c in candidates if c["age_days"] >= int(req.min_age_days)
        ]
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide either session_ids or min_age_days",
        )

    from pathlib import Path as _P
    deleted: list[str] = []
    errors: list[dict] = []
    for c in candidates:
        json_path = _P(c["json_path"])
        sid = c["session_id"]
        # Defence in depth: re-check audio_path doesn't exist now (the
        # scan was on a worker thread; a parallel sync could have
        # hydrated it). Refuse the delete if the WAV actually exists.
        audio = c.get("audio_path") or ""
        if audio and _P(audio).exists():
            errors.append({
                "session_id": sid,
                "error": "audio file exists now — not deleting",
            })
            continue
        # Delete the JSON + every sidecar (session_<id>.commitments.json,
        # session_<id>.item_status.json, etc.)
        stem = f"session_{sid}"
        try:
            for sidecar in json_path.parent.glob(f"{stem}.*"):
                try:
                    sidecar.unlink()
                except OSError as e:
                    errors.append({
                        "session_id": sid,
                        "error": f"sidecar {sidecar.name}: {e}",
                    })
            deleted.append(sid)
        except Exception as e:
            errors.append({"session_id": sid, "error": str(e)})

    logger.info(
        f"Deleted {len(deleted)} ghost session(s); "
        f"{len(errors)} error(s)")
    return {"deleted": deleted, "errors": errors}
