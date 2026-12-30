"""
The backend suite makes no outbound connection and never changes the
environment it runs in.

WHY THIS EXISTS
---------------
Two things a test run did that a test run must not do:

  * It called a real service. ``GET /models/free`` fetches a public
    model catalogue, and the every-GET sweep calls every parameterless
    GET, so each run of the suite made a live request to that host —
    slow when the network is slow, and a different result on a machine
    that is offline.
  * It could install software. ``server.py`` checks its speech
    libraries at import and pip-installs the app's requirements when
    one is missing. Tests that import the app through
    ``tests/_app_import.py`` opt out; a test that imported ``server``
    directly was safe only if another test had imported it first
    (repro 2026-12-18: one test file run on its own installed the full
    ML stack into the test environment and blocked for minutes).

conftest.py now closes both for every test, in any order. These tests
pin that it stays closed.
"""

import http.server
import os
import socket
import subprocess  # nosec B404 - fixed argv, runs this interpreter only
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import conftest
from _app_import import import_app

PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
              "http_proxy", "https_proxy", "all_proxy")


def _blocked_hosts():
    return {entry["host"] for entry in conftest.BLOCKED_OUTBOUND}


def test_a_named_host_cannot_be_reached():
    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(  # nosec B310 - fixed https URL, expected to be refused
            "https://example.com/", timeout=10)
    assert "example.com" in _blocked_hosts()


def test_a_public_address_is_refused_at_once_not_after_a_timeout():
    """192.0.2.1 is TEST-NET-1 (RFC 5737): reserved, never routed. An
    unguarded connect to it hangs until the timeout."""
    start = time.monotonic()
    with pytest.raises(conftest.OutboundNetworkBlocked):
        socket.create_connection(("192.0.2.1", 9), timeout=30)
    assert time.monotonic() - start < 5
    assert "192.0.2.1" in _blocked_hosts()


def test_loopback_still_works():
    """Tests that stand up a local server are the reason the guard is an
    allow-list for this machine rather than a blanket refusal."""
    class _Hello(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), _Hello)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}/"
        with urllib.request.urlopen(url, timeout=10) as resp:  # nosec B310 - loopback test server
            assert resp.read() == b"ok"
        with urllib.request.urlopen(  # nosec B310 - loopback test server
                f"http://localhost:{srv.server_port}/", timeout=10) as resp:
            assert resp.read() == b"ok"
    finally:
        srv.shutdown()
        srv.server_close()


def test_proxy_settings_are_cleared():
    """A proxy on this machine is a loopback address, so a request
    routed through it would pass an address check and still leave."""
    assert [v for v in PROXY_VARS if os.environ.get(v)] == []
    # Not getproxies(): on macOS and Windows it falls back to the system's
    # settings, which a test run can't clear. What goes through those is
    # refused by address, unless the proxy is on this machine.
    assert not {"http", "https", "all"} & set(
        urllib.request.getproxies_environment())


def test_the_free_model_list_stays_offline(monkeypatch):
    """The handler behind the request the every-GET sweep used to send
    for real. It must take its offline path: no models, no exception."""
    import asyncio

    import_app()
    import server

    monkeypatch.setitem(server._FREE_MODELS_CACHE, "at", 0.0)
    monkeypatch.setitem(server._FREE_MODELS_CACHE, "models", [])
    before = len(conftest.BLOCKED_OUTBOUND)

    out = asyncio.run(server.get_free_models())

    assert out == {"models": []}
    assert "openrouter.ai" in {
        e["host"] for e in conftest.BLOCKED_OUTBOUND[before:]}


def test_importing_conftest_opts_out_of_dependency_repair():
    """Checked in a fresh interpreter with the variable removed, so the
    result does not depend on which test happened to run first."""
    env = {k: v for k, v in os.environ.items()
           if k != "MEETING_RECORDER_SKIP_DEP_REPAIR"}
    out = subprocess.run(  # nosec B603 - fixed argv, no shell, no external input
        [sys.executable, "-c",
         "import os, conftest; "
         "print(os.environ.get('MEETING_RECORDER_SKIP_DEP_REPAIR'))"],
        capture_output=True, text=True, check=True, env=env,
        cwd=str(Path(__file__).parent),
    ).stdout.strip()
    assert out == "1"


def test_only_unaccounted_hosts_are_listed_at_the_end_of_a_run():
    """The end-of-run list has to stay empty on a normal run, or nobody
    reads it: the guard's own refusals and the one known call are left
    out, and a host nobody has accounted for is not."""
    before = list(conftest.BLOCKED_OUTBOUND)
    try:
        conftest.BLOCKED_OUTBOUND[:] = [
            {"host": "example.com", "via": "lookup of",
             "test": "backend/tests/test_suite_network.py::t (call)"},
            {"host": "openrouter.ai", "via": "lookup of",
             "test": "backend/tests/test_x.py::t (call)"},
            {"host": "api.example.com", "via": "lookup of",
             "test": "backend/tests/test_y.py::t (call)"},
        ]
        assert conftest.unexpected_blocked() == {
            "api.example.com": ["backend/tests/test_y.py::t"]}
    finally:
        conftest.BLOCKED_OUTBOUND[:] = before
