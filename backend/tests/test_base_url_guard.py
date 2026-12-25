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
    "https://user:pw@example.com/v1",     # credentials in the URL
    "http://api.example.com/v1",              # clear text to a named host
    "http://203.0.113.9/v1",                  # clear text to a public address
    "http://172.32.0.1/v1",                   # just outside 172.16/12
    # Link-local is not "the user's own network": 169.254.169.254 is the
    # instance metadata address on every large cloud, and it hands out
    # credentials to whoever asks over plain HTTP.
    "http://169.254.169.254/latest/meta-data/",
    "http://[::ffff:169.254.169.254]/latest/meta-data/",
    "http://169.254.10.20:11434/v1",
    "http://[fe80::1]:11434/v1",
    "http://0.0.0.0:8000/v1",                 # not an address to send to
    "http://[::]:8000/v1",
    "ftp://api.example.com/v1",
    "file:///etc/hosts",
    "javascript:alert(1)",
    # "/models" and the like are added at the end.
    "https://api.example.com/v1?key=x",
    "https://api.example.com/v1#frag",
    "https://api.example.com/v1?",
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
        recording_svc=None, settings=None, is_processing=False,
        reload_settings=lambda: None))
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


@pytest.mark.parametrize("path", [
    "/generativelanguage.googleapis", "/generativelanguage.googleapis.com/v1",
])
def test_a_key_does_not_go_to_google_because_the_path_says_so(
        monkeypatch, path):
    """Same origin as the saved endpoint, so the key is sent; it has to
    be sent THERE. It went to Google, in a query string."""
    _, calls = _list_models(monkeypatch, SAVED,
                            base_url=f"https://api.example.com{path}")
    assert calls == [("openai_compat", f"https://api.example.com{path}",
                      "main-key-placeholder")]


def test_only_ollamas_port_means_ollama(monkeypatch):
    """Its listing sends no key, so a hosted endpoint with the word in
    its address came back empty or refused."""
    url = "https://api.example.com/ollama:11434/v1"
    _, calls = _list_models(monkeypatch, SAVED, base_url=url)
    assert calls == [("openai_compat", url, "main-key-placeholder")]
    lan = "http://192.168.1.50:11434/v1"
    _, calls = _list_models(monkeypatch, dict(openai_base_url=lan))
    assert calls == [("ollama", lan, None)]


def test_local_ollama_listing_still_works(monkeypatch):
    _, calls = _list_models(
        monkeypatch, dict(openai_base_url="http://localhost:11434/v1"))
    assert calls == [("ollama", "http://localhost:11434/v1", None)]


# ── a redirect must not carry the key somewhere else ─────────────────
#
# The model-list fetch sends the stored API key in a header. urllib
# follows a 3xx by default and re-sends the request headers to the new
# address, so an endpoint that passed every check above could still
# hand the key to a host that passed none of them.

import http.server      # noqa: E402
import threading        # noqa: E402
import urllib.error     # noqa: E402


def _serve(handler):
    srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_the_model_list_fetch_does_not_follow_a_redirect(status):
    seen = []

    class _Target(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(dict(self.headers))
            body = b'{"data": []}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    target = _serve(_Target)

    class _Redirect(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header(
                "Location", f"http://127.0.0.1:{target.server_port}/models")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    first = _serve(_Redirect)
    try:
        with pytest.raises(urllib.error.HTTPError) as err:
            server._stdlib_get_json(
                f"http://127.0.0.1:{first.server_port}/v1/models",
                headers={"x-api-key": "placeholder"})
        assert err.value.code == status
        assert seen == [], "the redirect target was contacted"
    finally:
        first.shutdown()
        target.shutdown()


def test_the_model_list_fetch_still_reads_a_direct_answer():
    class _Models(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"data": [{"id": "m1"}]}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = _serve(_Models)
    try:
        assert server._stdlib_get_json(
            f"http://127.0.0.1:{srv.server_port}/v1/models") == {
                "data": [{"id": "m1"}]}
    finally:
        srv.shutdown()


# ── the client that sends the transcript ─────────────────────────────

@pytest.fixture
def openai_sdk(monkeypatch):
    """The two names core/summarizer.py takes from the SDK. Recorded, not
    imitated: with the real package a client built this way was checked
    not to follow a 307 or 308."""
    import sys
    built = SimpleNamespace(clients=[], transports=[])

    class DefaultAsyncHttpxClient:
        def __init__(self, **kw):
            built.transports.append(kw)

    class AsyncOpenAI:
        def __init__(self, **kw):
            built.clients.append(kw)
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(
        AsyncOpenAI=AsyncOpenAI,
        DefaultAsyncHttpxClient=DefaultAsyncHttpxClient))
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(
        AsyncAnthropic=object))
    # Imported against the stand-ins, so not left for other tests.
    monkeypatch.delitem(sys.modules, "core.summarizer", raising=False)
    yield built
    sys.modules.pop("core.summarizer", None)


def _summarizer(base_url):
    from core.summarizer import Summarizer
    return Summarizer(api_key="", model="m", provider="openai",
                      base_url=base_url, openai_api_key="key-placeholder")


@pytest.mark.parametrize("url", [
    "http://localhost.evil.example/v1", "http://api.example.com/v1",
    "http://169.254.169.254/latest",
])
def test_no_client_is_built_for_an_address_settings_would_refuse(
        openai_sdk, url):
    """config.env may hold one from before the check, or be edited."""
    with pytest.raises(ValueError, match="Base URL"):
        _summarizer(url)
    assert openai_sdk.clients == []


def test_the_client_does_not_follow_redirects(openai_sdk):
    _summarizer("https://api.example.com/v1")
    _summarizer("")     # the default provider
    assert openai_sdk.transports == [{"follow_redirects": False}] * 2
    assert all(c["http_client"] is not None for c in openai_sdk.clients)


# ── the reachability check in Diagnostics ────────────────────────────

def test_the_probe_neither_asks_metadata_addresses_nor_follows(monkeypatch):
    asked = []

    class _Metadata(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    target = _serve(_Metadata)

    class _Redirects(_Metadata):
        def do_GET(self):
            self.send_response(307)
            self.send_header(
                "Location", f"http://127.0.0.1:{target.server_port}/secret")
            self.end_headers()
    hop = _serve(_Redirects)
    try:
        ok, detail = server._probe_http(
            f"http://127.0.0.1:{hop.server_port}/v1/models")
        assert ok and "307" in detail       # something is listening
        assert asked == []
        ok, _ = server._probe_http(
            f"http://127.0.0.1:{target.server_port}/v1/models")
        assert ok and asked == ["/v1/models"]
    finally:
        target.shutdown(), hop.shutdown()
    ok, detail = server._probe_http("http://169.254.169.254/v1/models")
    assert not ok and "https" in detail


def test_diagnostics_names_an_address_that_is_refused(monkeypatch):
    monkeypatch.setattr(server.svc, "settings", SimpleNamespace(
        is_configured=True, ai_provider="openai", recordings_dir="",
        openai_base_url="http://nas.example/v1", live_copilot_enabled=False,
        claude_model="m"))
    checks = {c["id"]: c for c in server._gather_diagnostics()["checks"]}
    assert checks["main_provider"]["status"] == "error"
    assert "https://" in checks["main_provider"]["detail"]
