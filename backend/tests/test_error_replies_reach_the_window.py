"""A rejected or failed request must be readable where it was made.

The window and the extension call the backend from another origin, so a
reply without CORS headers is hidden from them: fetch() throws "Failed to
fetch" whatever the reply said. Both the 401 for a stale token and the
500 for an uncaught error used to be sent that way.
"""

from __future__ import annotations

import pytest

from _app_import import import_app

import_app()
import server  # noqa: E402

WINDOW = "http://tauri.localhost"
EXTENSION = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
TOKEN = "t" * 64


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(server, "_AUTH_TOKEN", TOKEN)
    monkeypatch.setattr(server, "_AUTH_DISABLED", False)
    return TestClient(server.app, raise_server_exceptions=False)


def _auth(origin=WINDOW):
    return {"Origin": origin, "Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def broken(monkeypatch):
    """A route whose service raises something nobody expected."""
    def boom():
        raise RuntimeError("Microphone in use by another app")
    monkeypatch.setattr(server.svc, "load_settings", boom)
    return "/sessions/ABCD1234"


@pytest.mark.parametrize("origin", [WINDOW, EXTENSION])
def test_a_rejected_token_can_be_read(client, origin):
    reply = client.get("/sessions", headers={
        "Origin": origin, "Authorization": "Bearer stale"})
    assert reply.status_code == 401
    assert reply.headers["access-control-allow-origin"] == origin
    assert reply.json()["title"] == "Unauthorized"


@pytest.mark.parametrize("origin", [WINDOW, EXTENSION])
def test_an_uncaught_error_can_be_read(client, broken, origin):
    reply = client.get(broken, headers=_auth(origin))
    assert reply.status_code == 500
    assert reply.headers["access-control-allow-origin"] == origin
    assert reply.headers["content-type"] == "application/problem+json"
    body = reply.json()
    assert body["detail"] == "Microphone in use by another app"
    assert body["exception_class"] == "RuntimeError"


def test_other_origins_still_get_no_access(client, broken):
    for path, headers in (("/sessions", {}), (broken, _auth())):
        reply = client.get(path, headers={
            **headers, "Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in reply.headers


def test_a_preflight_is_answered_without_a_token(client):
    """Browsers send none with it."""
    reply = client.options("/sessions", headers={
        "Origin": WINDOW, "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization"})
    assert reply.status_code == 200
    assert reply.headers["access-control-allow-origin"] == WINDOW


def test_a_preflight_from_elsewhere_is_refused(client):
    reply = client.options("/sessions", headers={
        "Origin": "https://evil.example",
        "Access-Control-Request-Method": "GET"})
    assert reply.status_code == 400


def test_an_error_after_the_reply_began_is_not_answered_twice():
    """A stream that breaks has already sent its 200."""
    import asyncio
    from routers.problems import AnswerUncaughtErrors

    async def streams_then_breaks(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": []})
        raise RuntimeError("model went away")

    sent = []

    async def send(message):
        sent.append(message["type"])

    async def run():
        await AnswerUncaughtErrors(streams_then_breaks)(
            {"type": "http", "method": "GET", "path": "/x", "headers": []},
            None, send)

    with pytest.raises(RuntimeError):
        asyncio.run(run())
    assert sent == ["http.response.start"]


# ── the token in a URL ───────────────────────────────────────────────

@pytest.mark.parametrize("path", [
    "/recording/transcript/stream",
    "/recording/screenshots/0",
    "/sessions/ABCD1234/audio",
    "/sessions/ABCD1234/screenshots/2",
])
def test_the_token_counts_in_a_url_the_browser_loads_itself(path):
    assert server._TOKEN_IN_URL.fullmatch(path)


@pytest.mark.parametrize("path", [
    "/sessions", "/settings", "/sessions/ABCD1234", "/openapi.json",
    "/sessions/ABCD1234/audio/x", "/x/recording/transcript/stream",
])
def test_the_token_counts_in_no_other_url(client, path):
    assert client.get(f"{path}?token={TOKEN}").status_code == 401


def test_the_token_in_a_url_never_allows_a_change(client):
    path = "/sessions/ABCD1234/audio"
    for method in ("POST", "DELETE", "PATCH"):
        reply = client.request(method, f"{path}?token={TOKEN}")
        assert reply.status_code == 401, method


def test_the_window_puts_the_token_in_no_other_url():
    """Reads the front end: a new <img> or EventSource with the token has
    to be let in here too."""
    import re
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "src"
    used = set()
    for file in [*src.rglob("*.tsx"), *src.rglob("*.ts")]:
        text = file.read_text(encoding="utf-8")
        built_here = re.findall(
            r"`\$\{\w+\}(/[^`]*?)\$\{authQ\}`", text)
        # Whoever asks for the token puts it in an address read here.
        if file.name not in ("api.ts", "use-media-url.ts"):
            assert text.count("authQuery()") == len(built_here), file
        # The function from src/lib/use-media-url.ts adds the token.
        built_there = re.findall(r"\bmediaUrl\(`(/[^`]*)`\)", text)
        # Each call to it is one of those, so none goes unread.
        assert len(built_there) == len(re.findall(r"\bmediaUrl\(", text)), file
        used.update(re.sub(r"\$\{[^}]+\}", "0", url)
                    for url in built_here + built_there)
    assert {"/sessions/0/audio", "/sessions/0/screenshots/0"} <= used, used
    assert len(used) >= 4, used
    for url in used:
        assert server._TOKEN_IN_URL.fullmatch(url), url


# ── model files and provider keys ────────────────────────────────────

@pytest.mark.parametrize("asked,used", [
    ({}, False),
    # Lightning passes None, which torch 2.6 reads as True.
    ({"weights_only": None}, False),
    ({"weights_only": False}, False),
    ({"weights_only": True}, True),
])
def test_a_caller_asking_for_weights_only_gets_that(asked, used):
    seen = {}

    def load(f, *args, **kwargs):
        seen.update(kwargs, f=f, args=args)
        return "model"

    wrapped = server._full_checkpoints_by_default(load)
    assert wrapped("m.bin", "cpu", **asked) == "model"
    assert seen == {"f": "m.bin", "args": ("cpu",), "weights_only": used}


def test_the_gemini_key_is_not_in_the_url(monkeypatch):
    asked = {}

    def fake(url, headers=None, timeout=8.0):
        asked.update(url=url, headers=headers)
        return {"models": []}

    monkeypatch.setattr(server, "_stdlib_get_json", fake)
    server._fetch_gemini_models("sample-key")
    assert "sample-key" not in asked["url"] and "?" not in asked["url"]
    assert asked["headers"]["x-goog-api-key"] == "sample-key"
