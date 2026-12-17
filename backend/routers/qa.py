"""Streaming Q&A routes (/qa/stream, /qa/inline-stream)."""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class QARequest(BaseModel):
    query: str
    top_k: int = 8
    client: Optional[str] = None
    project: Optional[str] = None


class QAInlineRequest(BaseModel):
    """Used by the in-call search panel's 'this call (AI)' mode. The
    `context` is the live-transcript text the frontend has accumulated
    so far; we hand it straight to Claude with no semantic retrieval."""
    query: str
    context: str


@routes.post("/qa/stream")
async def qa_stream(req: QARequest):
    """SSE endpoint that streams a Claude (or OpenAI-compatible) answer
    to the user's question, grounded in chunks retrieved from the
    semantic search index.

    Event sequence delivered to the client:

      event: sources
      data: [{session_id, display_name, similarity, ...}, ...]

      data: <text fragment>
      data: <text fragment>
      ...

      event: done
      data:

    The `sources` event fires before the first text fragment so the
    UI can render the citation panel while Claude is still typing. A
    final `done` event signals normal completion. Errors come through
    as an `event: error` so the client can show a clear failure state
    instead of just hanging on a closed stream.
    """
    logger = srv().logger
    svc = srv().svc
    from fastapi.responses import StreamingResponse
    import json as _json

    svc.load_settings()
    if not svc.qa_svc or not svc.qa_svc.is_ready:
        raise HTTPException(
            status_code=409,
            detail=("Q&A needs both the semantic-search index and an AI "
                    "provider configured. Save an Anthropic / OpenRouter / "
                    "Ollama key in Settings → AI Provider, then try again."),
        )
    if not (req.query or "").strip():
        raise HTTPException(status_code=400, detail="query cannot be empty")

    # Retrieve up front (synchronous, fast) so the `sources` event can
    # fire immediately when the SSE stream opens. If the retrieval
    # finds nothing, QAService.stream_answer emits a "no material"
    # answer instead of calling the LLM at all.
    sources = await asyncio.to_thread(
        svc.qa_svc.retrieve,
        req.query,
        max(1, min(20, req.top_k)),
        req.client,
        req.project,
    )

    async def event_stream():
        try:
            yield ": connected\n\n"
            # Source list event — the UI builds its citation panel from
            # this without having to parse anything out of the answer text.
            yield "event: sources\n"
            yield "data: " + _json.dumps(sources) + "\n\n"
            # Stream the answer text
            async for fragment in svc.qa_svc.stream_answer(req.query, sources):
                # Each fragment becomes a single `data:` line. JSON-encode
                # so embedded newlines / quotes don't break SSE framing.
                yield "data: " + _json.dumps({"text": fragment}) + "\n\n"
            yield "event: done\ndata: \n\n"
        except Exception as e:
            logger.exception(f"QA stream failed: {e}")
            yield "event: error\n"
            yield "data: " + _json.dumps({"error": str(e)}) + "\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@routes.post("/qa/inline-stream")
async def qa_inline_stream(req: QAInlineRequest):
    """SSE endpoint for the in-call 'ask about this call' mode.

    Mirrors /qa/stream's framing (data: text fragments, then `done` /
    `error` events) but skips the `sources` event and the retrieval
    step — the only context is the live-transcript blob the frontend
    sends in the request body. Faster (no embedding lookup, no source
    formatting) and cheaper (smaller prompt) than /qa/stream.
    """
    logger = srv().logger
    svc = srv().svc
    from fastapi.responses import StreamingResponse
    import json as _json

    svc.load_settings()
    if not svc.qa_svc or svc.summarizer is None:
        raise HTTPException(
            status_code=409,
            detail=("AI search needs a provider configured. Save an "
                    "Anthropic / OpenRouter / Ollama / Groq / Gemini "
                    "key in Settings → AI Provider, then try again."),
        )
    if not (req.query or "").strip():
        raise HTTPException(status_code=400, detail="query cannot be empty")

    async def event_stream():
        try:
            yield ": connected\n\n"
            async for fragment in svc.qa_svc.stream_inline_answer(
                req.query, req.context,
            ):
                yield "data: " + _json.dumps({"text": fragment}) + "\n\n"
            yield "event: done\ndata: \n\n"
        except Exception as e:
            logger.exception(f"QA inline stream failed: {e}")
            yield "event: error\n"
            yield "data: " + _json.dumps({"error": str(e)}) + "\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
