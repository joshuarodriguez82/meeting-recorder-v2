"""
Model roster routes: the live free-model list for the OpenRouter preset,
and the live model list of the configured AI provider (/models/free,
/providers/available-models).
"""

import asyncio
import time
from typing import Optional

from routers import RouteTable, srv
from utils.endpoint_guard import (
    is_host, llm_base_url_error, port_of, same_origin,
)

routes = RouteTable()


@routes.get("/models/free")
async def get_free_models(provider: str = "openrouter"):
    """Live free-model roster for the OpenRouter provider preset.
    Returns {models:[{value,label}]}; empty list on any failure (the UI
    keeps its bundled fallback list)."""
    _FREE_MODELS_CACHE = srv()._FREE_MODELS_CACHE
    _FREE_MODELS_TTL = srv()._FREE_MODELS_TTL
    _fetch_openrouter_free = srv()._fetch_openrouter_free
    logger = srv().logger
    if provider != "openrouter":
        return {"models": []}
    now = time.time()
    if (now - _FREE_MODELS_CACHE["at"]) < _FREE_MODELS_TTL and _FREE_MODELS_CACHE["models"]:
        return {"models": _FREE_MODELS_CACHE["models"]}
    try:
        models = await asyncio.to_thread(_fetch_openrouter_free)
    except Exception as e:
        logger.warning(f"OpenRouter free-model fetch failed ({e}); UI uses fallback")
        return {"models": _FREE_MODELS_CACHE["models"]}
    if models:
        _FREE_MODELS_CACHE["at"] = now
        _FREE_MODELS_CACHE["models"] = models
    return {"models": models}


@routes.get("/providers/available-models")
async def get_provider_available_models(
    provider: Optional[str] = None,
    base_url: Optional[str] = None,
    scope: Optional[str] = None,
):
    """Live model roster for the configured (or query-overridden) AI
    provider. The UI calls this on Settings open; the hardcoded
    GEMINI_MODELS / GROQ_MODELS / OLLAMA_MODELS lists are kept as
    fallbacks for offline / bad-key cases.

    ``scope=live`` reads ``live_*`` settings keys instead of the main
    ones so the Live Co-Pilot section can populate its own model
    dropdown without forcing the user to type model IDs by hand.
    Default scope is "main" — preserves existing call shape.

    Query params let the UI test a candidate provider+url BEFORE saving
    — same shape as the test-connection endpoint. When omitted, reads
    the currently-saved settings.

    A candidate ``base_url`` passes the same check a save does, and a
    stored key is sent only to the origin it was saved for. Settings
    calls this on every edit of the Base URL field, so a half-typed or
    newly chosen host is asked without a key."""
    _PROVIDER_MODELS_CACHE = srv()._PROVIDER_MODELS_CACHE
    _PROVIDER_MODELS_TTL = srv()._PROVIDER_MODELS_TTL
    _fetch_anthropic_models = srv()._fetch_anthropic_models
    _fetch_gemini_models = srv()._fetch_gemini_models
    _fetch_ollama_local_models = srv()._fetch_ollama_local_models
    _fetch_openai_compat_models = srv()._fetch_openai_compat_models
    logger = srv().logger
    svc = srv().svc
    s = svc.load_settings()
    # Scope routes BOTH the provider/url defaults and the API key
    # selection. The live config has its own anthropic + openai_compat
    # keys (live_anthropic_api_key, live_openai_api_key) so users can
    # point the tick model at a separate provider/account from the
    # main summarizer without leaking the main key.
    use_live = (scope or "").lower() == "live"
    if use_live:
        default_provider = (s.live_ai_provider or s.ai_provider or "anthropic")
        default_base = s.live_openai_base_url or s.openai_base_url or ""
        anthropic_key = s.live_anthropic_api_key or s.anthropic_api_key
        openai_key = s.live_openai_api_key or s.openai_api_key
    else:
        default_provider = s.ai_provider or "anthropic"
        default_base = s.openai_base_url or ""
        anthropic_key = s.anthropic_api_key
        openai_key = s.openai_api_key
    prov = (provider or default_provider or "anthropic").lower()
    base = (base_url or default_base or "").strip()
    if prov == "openai":
        # ``base`` may be a candidate the UI has not saved, so it gets
        # the same check a save does, before anything is requested.
        reason = llm_base_url_error(base)
        if reason:
            return {"models": [], "source": "empty", "provider": prov,
                    "error": f"Base URL {reason}."}
        # A stored key goes only to the endpoint it was saved for. A
        # candidate on any other origin is asked without one: local
        # servers answer anyway, and a hosted provider's list appears
        # once its URL and key are saved. Without this, trying a new
        # provider in Settings sent the previous provider's key to it,
        # and any caller could name a host to receive the key.
        if (use_live and s.live_openai_api_key
                and same_origin(base, s.live_openai_base_url)):
            openai_key = s.live_openai_api_key
        elif same_origin(base, s.openai_base_url):
            openai_key = s.openai_api_key
        else:
            openai_key = ""
    # Cache key gains the scope so the main + live sections don't
    # poison each other's caches (they may legitimately have different
    # results when keys differ between accounts).
    cache_key = (prov, base, "live" if use_live else "main")
    now = time.time()
    cached = _PROVIDER_MODELS_CACHE.get(cache_key)
    if cached and (now - cached["at"]) < _PROVIDER_MODELS_TTL:
        return {"models": cached["models"], "source": "cache",
                "provider": prov, "age_seconds": int(now - cached["at"])}

    models: list[dict] = []
    err: Optional[str] = None
    try:
        if prov == "anthropic":
            models = await asyncio.to_thread(
                _fetch_anthropic_models, anthropic_key)
        elif prov == "openai":
            # By the parsed host, never by text found in the URL: with
            # https://api.example.com/generativelanguage.googleapis the
            # key saved for example.com went to Google.
            if is_host(base, "generativelanguage.googleapis.com"):
                # Use Gemini's NATIVE endpoint (richer metadata) even
                # though the user's base_url points at /v1beta/openai/.
                # We have the key either way.
                models = await asyncio.to_thread(
                    _fetch_gemini_models, openai_key)
            elif port_of(base) == 11434:    # Ollama's own
                models = await asyncio.to_thread(
                    _fetch_ollama_local_models, base)
            else:
                models = await asyncio.to_thread(
                    _fetch_openai_compat_models, base, openai_key)
        else:
            err = f"Unknown provider: {prov!r}"
    except Exception as e:
        # Network failure, bad key, 4xx/5xx — surface the error message
        # but DON'T raise. UI catches the empty list + error string and
        # falls back to its hardcoded roster.
        err = f"{type(e).__name__}: {e}"
        logger.info(f"available-models fetch failed for {prov} {base!r}: {err}")

    if models:
        _PROVIDER_MODELS_CACHE[cache_key] = {"at": now, "models": models}
    return {
        "models": models,
        "source": "live" if models else "empty",
        "provider": prov,
        "error": err,
    }
