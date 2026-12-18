"""
A base URL for an OpenAI-compatible endpoint decides where transcript
text and a stored API key are sent. These tests pin what may be saved
as one, and that the model-list route never hands a stored key to an
endpoint it was not saved for.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from _app_import import import_app
from utils.endpoint_guard import llm_base_url_error, same_origin

import_app()
import server  # noqa: E402  (after import_app's env and stubs)


# ── what may be saved ────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "",                                   # unset
    "https://api.example.com/v1",
    "https://api.example.com:8443/v1/",
    "http://localhost:11434/v1",
    "http://LOCALHOST:1234",
    "http://127.0.0.1:1234/v1",
    "http://127.8.9.10:1234/v1",          # all of 127/8 is this machine
    "http://[::1]:11434/v1",
    "http://192.168.1.50:11434/v1",       # a server on the user's own network
    "http://10.0.0.7:8000/v1",
    "http://172.16.4.2:8000/v1",
    "http://[fd12:3456:789a::1]:8000/v1",
])
def test_accepted_base_urls(url):
    assert llm_base_url_error(url) is None


@pytest.mark.parametrize("url", [
    "http://localhost.evil.example/v1",       # not localhost
    "http://127.0.0.1.evil.example/v1",       # not an address
    "http://localhost@evil.example/v1",       # userinfo, host is evil.example
    "https://user:pw@api.example.com/v1",     # credentials in the URL
    "http://api.example.com/v1",              # clear text to a named host
    "http://203.0.113.9/v1",                  # clear text to a public address
    "http://172.32.0.1/v1",                   # just outside 172.16/12
    "ftp://api.example.com/v1",
    "file:///etc/hosts",
    "javascript:alert(1)",
    "api.example.com/v1",                     # no scheme
    "https:///v1",                            # no host
    "https://api.example.com/v1\nOPENAI_API_KEY=x",   # a second config.env line
    "https://api.example.com/ v1",
    "http://[::1/v1",                         # does not parse
])
def test_rejected_base_urls(url):
    assert llm_base_url_error(url)


def test_same_origin_compares_scheme_host_and_port():
    assert same_origin("https://api.example.com/v1", "https://API.example.com/v1/")
    assert same_origin("https://api.example.com/v1", "https://api.example.com:443/x")
    assert same_origin("http://localhost:11434/v1", "http://localhost:11434")
    assert not same_origin("https://api.example.com/v1", "https://api.example.org/v1")
    assert not same_origin("https://api.example.com/v1", "http://api.example.com/v1")
    assert not same_origin("http://localhost:11434", "http://localhost:1234")
    assert not same_origin("https://api.example.com/v1", "")
    assert not same_origin("", "")


# ── POST /settings ───────────────────────────────────────────────────

class _ReachedSave(Exception):
    """Raised by the fake save_to_env: the handler got past validation."""


# The fields POST /settings requires, with the values a fresh install
# sends; everything else in SettingsDTO has a default.
_REQUIRED = {
    "anthropic_api_key": "", "whisper_model": "base",
    "hf_token": "",  # nosec B105 - empty value in a synthetic payload
    "max_speakers": 6, "recordings_dir": "", "email_to": "",
    "claude_model": "", "notify_minutes_before": 5,
    "auto_process_after_stop": True, "launch_on_startup": False,
    "auto_follow_up_email": False, "retention_enabled": False,
    "retention_processed_days": 30, "retention_unprocessed_days": 90,
    "is_configured": False,
}


def _save(monkeypatch, **fields):
    class _FakeSettings:
        @staticmethod
        def save_to_env(**_kw):
            raise _ReachedSave()

    monkeypatch.setattr(server, "Settings", _FakeSettings)
    monkeypatch.setattr(server, "svc", SimpleNamespace(
        recording_svc=None, settings=None))
    payload = server.SettingsDTO(**{**_REQUIRED, **fields})
    return asyncio.run(server.save_settings(payload))


@pytest.mark.parametrize("field", ["openai_base_url", "live_openai_base_url"])
def test_save_refuses_a_bad_base_url_before_writing_anything(monkeypatch, field):
    with pytest.raises(HTTPException) as err:
        _save(monkeypatch, **{field: "http://localhost.evil.example/v1"})
    assert err.value.status_code == 400
    assert "Base URL" in err.value.detail


@pytest.mark.parametrize("field", ["openai_base_url", "live_openai_base_url"])
def test_save_accepts_a_good_base_url(monkeypatch, field):
    with pytest.raises(_ReachedSave):
        _save(monkeypatch, **{field: "  http://localhost:11434/v1  "})


# ── GET /providers/available-models ──────────────────────────────────

def _list_models(monkeypatch, settings, **query):
    """Run the route with fake fetchers; return (response, calls) where
    calls is every (fetcher, base_url, key) the route made."""
    calls = []

    def openai_compat(base_url, api_key):
        calls.append(("openai_compat", base_url, api_key))
        return [{"value": "m", "label": "m"}]

    def ollama(base_url):
        calls.append(("ollama", base_url, None))
        return [{"value": "m", "label": "m"}]

    def gemini(api_key):
        calls.append(("gemini", None, api_key))
        return [{"value": "m", "label": "m"}]

    defaults = dict(
        ai_provider="openai", openai_base_url="", openai_api_key="",
        anthropic_api_key="", live_ai_provider="", live_openai_base_url="",
        live_openai_api_key="", live_anthropic_api_key="")
    defaults.update(settings)
    monkeypatch.setattr(server, "svc", SimpleNamespace(
        load_settings=lambda: SimpleNamespace(**defaults)))
    monkeypatch.setattr(server, "_PROVIDER_MODELS_CACHE", {})
    monkeypatch.setattr(server, "_fetch_openai_compat_models", openai_compat)
    monkeypatch.setattr(server, "_fetch_ollama_local_models", ollama)
    monkeypatch.setattr(server, "_fetch_gemini_models", gemini)
    out = asyncio.run(server.get_provider_available_models(**query))
    return out, calls


SAVED = dict(openai_base_url="https://api.example.com/v1",
             openai_api_key="main-key-placeholder")


def test_saved_endpoint_gets_its_key(monkeypatch):
    out, calls = _list_models(monkeypatch, SAVED)
    assert calls == [("openai_compat", "https://api.example.com/v1",
                      "main-key-placeholder")]
    assert out["models"]


def test_candidate_on_the_saved_origin_gets_the_key(monkeypatch):
    _, calls = _list_models(monkeypatch, SAVED,
                            base_url="https://api.example.com/v2/")
    assert calls == [("openai_compat", "https://api.example.com/v2/",
                      "main-key-placeholder")]


def test_candidate_on_another_host_is_asked_without_the_key(monkeypatch):
    _, calls = _list_models(monkeypatch, SAVED,
                            base_url="https://other.example.org/v1")
    assert calls == [("openai_compat", "https://other.example.org/v1", "")]


def test_candidate_on_the_same_host_over_clear_text_gets_no_key(monkeypatch):
    out, calls = _list_models(monkeypatch, SAVED,
                              base_url="http://api.example.com/v1")
    assert calls == []          # refused before any request
    assert out["models"] == [] and "Base URL" in out["error"]


def test_bad_candidate_is_refused_without_a_request(monkeypatch):
    out, calls = _list_models(monkeypatch, SAVED,
                              base_url="http://localhost.evil.example:11434/v1")
    assert calls == []
    assert out["models"] == [] and "Base URL" in out["error"]


def test_live_scope_never_borrows_the_main_key_for_another_host(monkeypatch):
    settings = dict(SAVED, live_ai_provider="openai",
                    live_openai_base_url="https://live.example.net/v1",
                    live_openai_api_key="")
    _, calls = _list_models(monkeypatch, settings, scope="live")
    assert calls == [("openai_compat", "https://live.example.net/v1", "")]


def test_live_scope_uses_the_live_key_on_the_live_endpoint(monkeypatch):
    settings = dict(SAVED, live_ai_provider="openai",
                    live_openai_base_url="https://live.example.net/v1",
                    live_openai_api_key="live-key-placeholder")
    _, calls = _list_models(monkeypatch, settings, scope="live")
    assert calls == [("openai_compat", "https://live.example.net/v1",
                      "live-key-placeholder")]


def test_live_scope_falls_back_to_the_main_endpoint_with_its_own_key(monkeypatch):
    settings = dict(SAVED, live_ai_provider="openai",
                    live_openai_base_url="", live_openai_api_key="")
    _, calls = _list_models(monkeypatch, settings, scope="live")
    assert calls == [("openai_compat", "https://api.example.com/v1",
                      "main-key-placeholder")]


def test_gemini_key_only_goes_out_for_the_saved_gemini_endpoint(monkeypatch):
    gem = "https://generativelanguage.googleapis.com/v1beta/openai/"
    settings = dict(openai_base_url=gem, openai_api_key="main-key-placeholder")
    _, calls = _list_models(monkeypatch, settings)
    assert calls == [("gemini", None, "main-key-placeholder")]
    # A candidate that only contains the Google host name in its path is
    # another endpoint: it gets no key.
    _, calls = _list_models(
        monkeypatch, settings,
        base_url="https://other.example.org/generativelanguage.googleapis")
    assert calls and all(key in ("", None) for _, _, key in calls)


def test_local_ollama_listing_still_works(monkeypatch):
    _, calls = _list_models(
        monkeypatch, dict(openai_base_url="http://localhost:11434/v1"))
    assert calls == [("ollama", "http://localhost:11434/v1", None)]
