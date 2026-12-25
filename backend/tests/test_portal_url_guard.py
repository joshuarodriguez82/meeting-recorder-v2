"""
The portal push target is checked as a parsed URL, and a redirect never
carries the edit token anywhere.

WHY THIS EXISTS
---------------
The api base a push targets comes from a pasted connection block, and
the bindings file that stores it is user-editable on disk. The check on
it was a string prefix test, which accepts any host whose NAME merely
starts with ``localhost`` or ``127.0.0.1``:

    http://localhost.evil.example      plain http, attacker's host
    http://127.0.0.1.evil.example      same
    http://localhost@evil.example      "localhost" is the userinfo

Each of those would have received the register and the ``X-Edit-Token``
header in clear text. Separately, the stdlib follows a 3xx by default
and re-sends custom headers to the new location, so a portal answering
with a redirect could forward the token to a third host.

The redirect cases below run against real loopback HTTP servers rather
than a patched opener: the behaviour under test IS the opener.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import threading

import pytest

from tests._app_import import _stub_optional_modules

_stub_optional_modules()

from services import portal_push_service as pps  # noqa: E402
from services.portal_push_service import (  # noqa: E402
    PortalPermanent, PortalPushService,
)
from tests.test_portal_push import TOKEN, fake_secrets  # noqa: E402,F401


@pytest.mark.parametrize("url", [
    "https://portal.example/api",
    "https://abc123.execute-api.example.com/prod",
    "http://localhost:8080",
    "http://LOCALHOST:8080/api",
    "http://127.0.0.1:8080/api",
    "http://[::1]:8080",
])
def test_real_portal_urls_are_accepted(url):
    assert pps.base_url_error(url) is None


@pytest.mark.parametrize("url", [
    "http://localhost.evil.example",
    "http://127.0.0.1.evil.example/api",
    "http://localhost@evil.example",
    "http://127.0.0.1:8080@evil.example",
    "https://user:pw@example.com/api",
    "http://portal.example/api",
    "file:///etc/hosts",
    "ftp://portal.example/api",
    "https://",
    "",
    # A port that is not a number only fails when the request is made;
    # it is refused when the URL is first seen instead.
    "https://portal.example:notaport/api",
    "https://portal.example:99999/api",
    # The path of the customer is added at the end.
    "https://portal.example/api?x=1",
    "https://portal.example/#/clients",
    # The URL is stored and logged as one line.
    "https://portal.example/api path",
    "https://portal.example/api\nX-Injected: 1",
    "https://portal.example/api\t",
])
def test_spoofed_and_unsafe_urls_are_refused(url):
    assert pps.base_url_error(url) is not None


def test_a_connection_block_with_a_spoofed_api_host_is_refused():
    block = json.dumps({
        "portal": "https://portal.example",
        "api": "http://localhost.evil.example/prod",
        "opportunity": "Genesys Migration",
        "customerId": "00000000-0000-4000-8000-000000000001",
        "editToken": TOKEN,
    })
    with pytest.raises(ValueError) as e:
        pps.parse_connection(block)
    assert TOKEN not in str(e.value)


def test_bind_refuses_a_spoofed_api_host(tmp_path, fake_secrets):  # noqa: F811
    svc = PortalPushService(tmp_path, get_portal_url=lambda: "")
    with pytest.raises(ValueError):
        svc.bind("acme", "genesys migration", customer_id="cust-1",
                 opportunity_name="Genesys Migration", parent_name="",
                 edit_token=TOKEN,
                 api_base="http://127.0.0.1.evil.example/prod")


# ── redirects ────────────────────────────────────────────────────────


class _Target(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def _record(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        type(self).seen.append({
            "method": self.command,
            "token": self.headers.get("X-Edit-Token"),
        })
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST = _record

    def log_message(self, *a):
        pass


def _redirector(code: int, location: str):
    class _Redirector(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(code)
            self.send_header("Location", location)
            self.end_headers()

        def log_message(self, *a):
            pass

    return _Redirector


@pytest.fixture
def servers():
    started = []

    def start(handler):
        srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        started.append(srv)
        return srv

    _Target.seen = []
    yield start
    for srv in started:
        srv.shutdown()
        srv.server_close()


def _bound(folder, api_base, customer_id="cust-1"):
    """A service with one binding and the register it pushes."""
    svc = PortalPushService(folder, get_portal_url=lambda: "")
    svc.bind("acme", "genesys migration", customer_id=customer_id,
             opportunity_name="Genesys Migration", parent_name="",
             edit_token=TOKEN, api_base=api_base)
    svc.register_path("acme", "genesys migration").write_text(
        json.dumps({"client": "acme", "action_items": []}),
        encoding="utf-8")
    return svc


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_a_redirect_is_refused_and_the_token_goes_nowhere(
        tmp_path, fake_secrets, servers, code):  # noqa: F811
    target = servers(_Target)
    portal = servers(_redirector(
        code, f"http://127.0.0.1:{target.server_port}/elsewhere"))

    svc = _bound(tmp_path, f"http://127.0.0.1:{portal.server_port}")

    with pytest.raises(PortalPermanent) as e:
        svc.push("acme", "genesys migration")

    assert _Target.seen == [], "the redirect target must never be contacted"
    assert TOKEN not in str(e.value)
    # A wrong URL is not something a retry fixes.
    binding = svc.binding_for("acme", "genesys migration")
    assert "redirect refused" in binding["last_push_result"]
    assert not binding.get("broken")


# ── what goes into the address, and what comes back out ──────────────

def test_the_customer_id_stays_one_part_of_the_path(
        tmp_path, fake_secrets, monkeypatch):  # noqa: F811
    asked = []

    def record(req, timeout):
        asked.append(req.full_url)
        raise OSError("not reached")
    monkeypatch.setattr(pps, "_open_url", record)
    svc = _bound(tmp_path, "https://portal.example/api",
                 customer_id="../../admin?x=/y")
    with pytest.raises(pps.PortalTransient):
        svc.push("acme", "genesys migration")
    assert asked == ["https://portal.example/api/customers/"
                     "..%2F..%2Fadmin%3Fx%3D%2Fy/engagement/ingest"]


def test_an_error_page_cannot_give_away_part_of_the_token(
        tmp_path, fake_secrets, servers):  # noqa: F811
    """The answer was cut to 300 characters first. A token across that
    line was no longer recognised, and most of it was stored and shown."""
    answer = ("x" * (300 - len(TOKEN) + 2) + TOKEN).encode()

    class _Echo(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(400)
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *a):
            pass
    srv = servers(_Echo)
    svc = _bound(tmp_path, f"http://127.0.0.1:{srv.server_port}")
    with pytest.raises(PortalPermanent) as e:
        svc.push("acme", "genesys migration")
    stored = (tmp_path / pps.BINDINGS_FILENAME).read_text()
    for text in (str(e.value), stored):
        assert TOKEN[:10] not in text


def test_settings_refuses_a_portal_address_that_would_be_refused_later(
        monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from routers import settings as route
    saved = []
    server = SimpleNamespace(
        Settings=SimpleNamespace(save_to_env=lambda **kw: saved.append(kw)),
        _ensure_auto_record_service=None, _reconcile_archive=None,
        logger=None, svc=SimpleNamespace(
            recording_svc=None,
            settings=SimpleNamespace(portal_url="https://portal.example")))
    monkeypatch.setattr(route, "srv", lambda: server)
    payload = SimpleNamespace(
        model_dump=dict, openai_base_url="", live_openai_base_url="",
        portal_url="http://localhost@evil.example")
    with pytest.raises(HTTPException) as e:
        asyncio.run(route.save_settings(payload))
    assert e.value.status_code == 400 and "Portal" in e.value.detail
    assert saved == []
