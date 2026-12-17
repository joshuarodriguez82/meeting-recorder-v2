"""
Session export route: export one session's files to its client's
export folder, or to the recordings folder when none is set
(/sessions/{session_id}/export).
"""

import asyncio
from fastapi import HTTPException

from routers import RouteTable, srv

routes = RouteTable()


@routes.post("/sessions/{session_id}/export")
async def export_session(session_id: str):
    """
    Manually export a session's artifacts. Routes to the session's
    client's designated folder if one is set, otherwise falls back to
    the recordings dir.
    """
    _client_export_folder = srv()._client_export_folder
    svc = srv().svc
    svc.load_settings()
    session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    target = _client_export_folder(session)

    def _do():
        # Text artifacts only — small (KB) and safe to write
        # synchronously. v2.19+: the raw WAV never goes to a network
        # folder from any path (the Drive-stall rule).
        return svc.export_svc.export_all(
            session, target_dir=target, copy_audio=False)

    paths = await asyncio.to_thread(_do)
    return {"ok": True, "target_dir": target or svc.settings.recordings_dir,
            "paths": paths}
