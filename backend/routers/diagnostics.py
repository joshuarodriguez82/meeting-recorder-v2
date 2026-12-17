"""
Diagnostics, support bundle export, and LLM connectivity test
(/diagnostics/*).
"""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel
from utils import diagnostics_bundle

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/diagnostics")
async def get_diagnostics():
    _gather_diagnostics = srv()._gather_diagnostics
    svc = srv().svc
    svc.load_settings()
    return await asyncio.to_thread(_gather_diagnostics)


@routes.get("/diagnostics/export/preview")
async def diagnostics_export_preview():
    """What an export WOULD contain, without writing one.

    The Settings card renders this before the user clicks, so nobody
    ever finds out what they shared after they have already shared it.
    """
    return {
        "members": diagnostics_bundle.preview_members(),
        "descriptions": diagnostics_bundle.MEMBER_DESCRIPTIONS,
        "excluded": diagnostics_bundle.EXCLUDED_STATEMENT,
    }


@routes.post("/diagnostics/export")
async def diagnostics_export():
    """Write a single support zip and report exactly what went into it.

    Replaces the five hand-written ``.bat`` scripts it used to take to
    get this same material off a user's machine. Everything in it is
    counts, versions, enums and log tails; the settings snapshot is
    allow-list redacted (see utils/diagnostics_bundle.py).
    """
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    try:
        result = await asyncio.to_thread(
            diagnostics_bundle.build_diagnostics_zip,
            settings=svc.settings,
        )
    except Exception as e:
        logger.exception(f"Diagnostics export failed: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Could not build the diagnostics zip: {e}")
    logger.info(
        f"Diagnostics export written: {result['filename']} "
        f"({result['bytes']} bytes, {len(result['members'])} members)")
    return result


class LLMTestRequest(BaseModel):
    # "main" (default) → svc.summarizer; "live" → svc.live_summarizer.
    # The Live Co-Pilot Settings card uses scope="live" to probe its
    # own provider config without touching the main summarizer.
    scope: Optional[str] = "main"


@routes.post("/diagnostics/llm-test")
async def diagnose_llm_connection(req: Optional[LLMTestRequest] = None):
    """Fire a tiny chat completion against the configured AI provider so
    the UI can give the user actionable "is my key / base URL / model
    actually reachable" feedback BEFORE the next summary fails.

    Common failure modes this surfaces directly:
      - Wrong base_url (Ollama 11434 not running, Gemini compat URL
        misspelled, etc.) → connection-refused / 404 / DNS error.
      - Bad API key → 401/403 from the provider.
      - Wrong model id → 404 from the provider with a clear message.
      - Provider reachable but returning unexpected payloads → caught
        and surfaced as "responded but didn't return a chat
        completion."

    ``scope`` in the request body picks which summarizer to test —
    "main" (default) uses ``svc.summarizer``, "live" uses
    ``svc.live_summarizer`` so the Live Co-Pilot card can verify its
    own provider config in isolation from the main path.

    Doesn't touch settings — purely a read against whatever's currently
    configured. ~1 token in/out so it's nearly free against any
    rate-limited backend. ~10s timeout so a stuck endpoint can't hang
    the diagnostics page indefinitely."""
    svc = srv().svc
    s = svc.load_settings()
    use_live = ((req and req.scope) or "main").lower() == "live"
    if use_live:
        summarizer = svc.live_summarizer or svc.summarizer
        provider_name = (s.live_ai_provider or s.ai_provider or "anthropic")
        model_name = (s.live_claude_model or s.claude_model or "")
    else:
        summarizer = svc.summarizer
        provider_name = s.ai_provider or "anthropic"
        model_name = s.claude_model or ""
    if not summarizer:
        return {
            "ok": False,
            "provider": provider_name,
            "model": model_name,
            "scope": "live" if use_live else "main",
            "latency_ms": 0,
            "error": (
                "Live summarizer not initialized — save Settings (with the "
                "Live Co-Pilot override enabled), then try again."
                if use_live else
                "Summarizer not initialized — set up an AI provider in "
                "Settings, save, then try again."
            ),
        }
    import time as _t
    t0 = _t.monotonic()
    try:
        # Single-message chat completion. The summarizer wrapper handles
        # both Anthropic and OpenAI-compat surfaces, so this exercises
        # the same code path summary/extract uses without needing two
        # bespoke probes.
        reply = await asyncio.wait_for(
            summarizer._chat(
                "Reply with the single word OK.",
                max_tokens=8,
            ),
            timeout=10.0,
        )
        latency_ms = int((_t.monotonic() - t0) * 1000)
        return {
            "ok": True,
            "provider": provider_name,
            "model": model_name,
            "scope": "live" if use_live else "main",
            "latency_ms": latency_ms,
            "reply": (reply or "").strip()[:80],
        }
    except asyncio.TimeoutError:
        return {
            "ok": False,
            "provider": provider_name,
            "model": model_name,
            "scope": "live" if use_live else "main",
            "latency_ms": int((_t.monotonic() - t0) * 1000),
            "error": (
                "Provider didn't respond within 10s. The endpoint may "
                "be unreachable, the model may be cold-loading (Ollama), "
                "or the URL may be wrong."
            ),
        }
    except Exception as e:
        # Anthropic/OpenAI client exceptions stringify into useful
        # diagnostics ("401 Unauthorized", "404 model not found",
        # "Connection refused"). Surface the raw message verbatim — it's
        # what an operator would want to see.
        return {
            "ok": False,
            "provider": provider_name,
            "model": model_name,
            "scope": "live" if use_live else "main",
            "latency_ms": int((_t.monotonic() - t0) * 1000),
            "error": f"{type(e).__name__}: {e}",
        }
