"""
Semantic search routes: query the session embedding index, report its
status, embed one session, and backfill embeddings for the library
(/search/semantic, /search/index/status, /sessions/{session_id}/embed,
/search/index/backfill).
"""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class SemanticSearchRequest(BaseModel):
    query: str
    top_k: int = 10
    client: Optional[str] = None
    project: Optional[str] = None


@routes.post("/search/semantic")
async def semantic_search(req: SemanticSearchRequest):
    """Run a vector search across every indexed session's chunks.
    Returns up to top_k hits ordered by cosine similarity. Filters
    (client / project) narrow the candidate pool BEFORE ranking so a
    scoped search isn't drowned out by closer matches in other clients."""
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.search_svc:
        raise HTTPException(status_code=500, detail="Search service unavailable")
    if not (req.query or "").strip():
        return {"results": [], "query": req.query}
    try:
        results = await asyncio.to_thread(
            svc.search_svc.search,
            req.query,
            max(1, min(50, req.top_k)),
            req.client,
            req.project,
        )
        return {"results": results, "query": req.query}
    except Exception as e:
        logger.exception("Semantic search failed")
        raise HTTPException(status_code=500, detail=str(e))


@routes.get("/search/index/status")
async def search_index_status():
    """How many sessions are currently in the semantic index, vs total
    session count. Drives the Settings backfill UI's progress hint."""
    svc = srv().svc
    svc.load_settings()
    if not svc.search_svc:
        return {"available": False, "total_sessions": 0,
                "indexed_sessions": 0, "model_id": ""}
    return await asyncio.to_thread(svc.search_svc.index_status)


@routes.post("/sessions/{session_id}/embed")
async def embed_session(session_id: str):
    """Embed (or re-embed) one session's transcript for semantic search.
    Idempotent — running twice produces the same result, the second
    write just overwrites the existing sidecar. Used by the backfill
    UI in Settings to walk every session that's missing an index entry."""
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.search_svc:
        raise HTTPException(status_code=500, detail="Search service unavailable")
    try:
        ok = await asyncio.to_thread(svc.search_svc.index_session, session_id)
    except Exception as e:
        logger.exception("Embed failed")
        raise HTTPException(status_code=500, detail=str(e))
    if not ok:
        # Session has no segments yet OR sentence-transformers isn't
        # installed. 200 with embedded=False so callers can keep walking
        # through a backfill list rather than treating one no-op as fatal.
        return {"embedded": False, "session_id": session_id}
    return {"embedded": True, "session_id": session_id}


@routes.post("/search/index/backfill")
async def search_index_backfill(limit: int = 50):
    """Embed up to `limit` sessions that don't have an index entry yet.

    Designed to be called repeatedly from the UI in batches so the user
    sees progress. Each call processes whichever sessions are still
    missing — when indexed_sessions == total_sessions, the UI knows
    backfill is done.

    Capped by `limit` so the FastAPI request doesn't sit on the event
    loop for several minutes if the user has 100s of unindexed sessions.
    """
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.search_svc:
        raise HTTPException(status_code=500, detail="Search service unavailable")

    def _backfill_one_batch():
        recordings_dir = svc.search_svc._session_service.recordings_dir
        all_sessions = svc.search_svc._session_service.list_sessions()
        # Only embed processed sessions — sessions without segments would
        # produce no chunks and waste a model load.
        candidates = [
            s for s in all_sessions
            if s.get("has_transcript")
            # A session with only a legacy .embeddings.pkl (pre-migration,
            # never loaded — see services/search_service.py) has no .npz
            # here and is correctly treated as still needing a rebuild.
            and not (recordings_dir / f"session_{s['session_id']}.embeddings.npz").exists()
        ]
        embedded: list[str] = []
        for s in candidates[:limit]:
            try:
                if svc.search_svc.index_session(s["session_id"]):
                    embedded.append(s["session_id"])
            except Exception as e:
                logger.warning(f"Backfill failed for {s['session_id']}: {e}")
        return {
            "embedded": embedded,
            "embedded_count": len(embedded),
            "remaining": max(0, len(candidates) - len(embedded)),
        }

    try:
        return await asyncio.to_thread(_backfill_one_batch)
    except Exception as e:
        logger.exception("Backfill failed")
        raise HTTPException(status_code=500, detail=str(e))
