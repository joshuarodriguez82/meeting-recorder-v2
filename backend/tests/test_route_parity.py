"""
Route-parity guard.

server.py is a 6,800-line, 113-route monolith with no endpoint-level
tests. This guard is the safety net for the router split (and any future
route change): it imports the app headlessly and asserts the FULL route
table matches a committed golden snapshot. Moving a route into a router
module must leave (path, methods) byte-for-byte identical — if the split
drops, renames, or changes the method of any route, this fails.

The golden file (route_table.golden.json) is regenerated intentionally
only when routes are deliberately added/removed:

    MEETING_RECORDER_SKIP_DEP_REPAIR=1 python -c \
      "import json,sys; sys.path.insert(0,'backend'); \
       from tests._app_import import import_app, route_table; \
       json.dump(route_table(import_app()), \
                 open('backend/tests/route_table.golden.json','w'), indent=1)"

A red diff here on a refactor PR means a route was lost — not that the
golden is stale.
"""

import json
from pathlib import Path

from _app_import import import_app, route_table

_GOLDEN = Path(__file__).parent / "route_table.golden.json"


def test_app_imports_headlessly():
    app = import_app()
    assert app is not None
    assert len(route_table(app)) > 100  # sanity: full table, not a stub


def test_route_table_matches_golden():
    app = import_app()
    current = route_table(app)
    golden = json.loads(_GOLDEN.read_text())
    # Normalize golden's inner lists (JSON has no tuples) for comparison.
    golden = sorted([[p, sorted(m)] for p, m in golden])

    cur_set = {(p, tuple(m)) for p, m in current}
    gold_set = {(p, tuple(m)) for p, m in golden}
    missing = sorted(gold_set - cur_set)
    added = sorted(cur_set - gold_set)
    assert not missing and not added, (
        f"Route table drifted from golden.\n"
        f"  MISSING (in golden, not in app): {missing}\n"
        f"  ADDED   (in app, not in golden): {added}\n"
        f"If this change is intentional, regenerate the golden (see "
        f"module docstring)."
    )


def test_critical_routes_present():
    """A few load-bearing routes spelled out explicitly, so a golden
    regenerated at the wrong moment can't silently bless their removal."""
    paths = {p for p, _ in route_table(import_app())}
    for must in (
        "/health",
        "/recording/start",
        "/recording/stop",
        "/sessions",
        "/briefing/extension-import",
    ):
        assert must in paths, f"missing critical route {must}"


def test_literal_session_routes_precede_the_catch_all():
    """/sessions/{session_id} matches literal segments too, so any
    /sessions/<literal> route registered after it is dead — the request
    falls into the catch-all and 404s as a missing session.

    Caught /sessions/diagnostics registered ~900 lines too late
    (2026-08-07). The golden route table can't catch this: the route is
    present either way, only unreachable.
    """
    app = import_app()
    paths = [r.path for r in app.routes if hasattr(r, "path")]
    catch_all = paths.index("/sessions/{session_id}")
    for literal in (
        "/sessions/diagnostics", "/sessions/unprocessed",
        "/sessions/archive-status",
    ):
        assert literal in paths, f"{literal} missing"
        assert paths.index(literal) < catch_all, (
            f"{literal} is registered AFTER /sessions/{{session_id}} and is "
            f"therefore unreachable — move it above the catch-all")


def _middleware_stack(app):
    """(middleware class, dispatch function) outermost first. Starlette
    renamed the kwargs attribute across releases, hence both names."""
    rows = []
    for m in app.user_middleware:
        kwargs = getattr(m, "kwargs", None) or getattr(m, "options", None) or {}
        dispatch = kwargs.get("dispatch")
        rows.append((m.cls.__name__, getattr(dispatch, "__name__", None)))
    return rows


def test_middleware_stack_is_cors_outermost():
    """CORSMiddleware goes around the token check and the catch for
    uncaught errors, so a 401 and a 500 carry its headers: without them
    the window can't read the reply at all. app.middleware() and
    add_middleware() both insert at the front, so the stack is the
    reverse of registration order in server.py."""
    assert _middleware_stack(import_app()) == [
        ("CORSMiddleware", None),
        ("AnswerUncaughtErrors", None),
        ("BaseHTTPMiddleware", "require_backend_token"),
    ]


def test_no_websocket_route_goes_unauthenticated():
    """The token check is HTTP middleware: it never sees a WebSocket.
    Adding the first one means authenticating it, then changing this."""
    from starlette.routing import WebSocketRoute

    assert [r.path for r in import_app().routes
            if isinstance(r, WebSocketRoute)] == []


def test_problem_details_handlers_are_registered():
    """Every error path answers application/problem+json; losing one of
    these registrations falls back to FastAPI's default body shape."""
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    handlers = import_app().exception_handlers
    assert handlers[StarletteHTTPException].__name__ == (
        "_problem_http_exception_handler")
    assert handlers[RequestValidationError].__name__ == (
        "_problem_validation_handler")
    assert handlers[Exception].__name__ == "_problem_unhandled_handler"


def test_lifecycle_hooks_are_registered_once():
    """One startup hook and one shutdown hook, each registered a single
    time. A second registration would start every background loop
    twice; a missing one leaves the backend up with no watchdogs, no
    crash recovery and no backend.stop event."""
    router = import_app().router
    assert [f.__name__ for f in router.on_startup] == ["startup"]
    assert [f.__name__ for f in router.on_shutdown] == ["_shutdown_event_log"]


def test_auth_and_problem_details_answer_end_to_end(monkeypatch):
    """The moved middleware and handlers read server.py state at call
    time: a patch on server._AUTH_DISABLED must reach the middleware,
    and errors must still come back as application/problem+json."""
    import sys
    from fastapi.testclient import TestClient

    app = import_app()
    server = sys.modules["server"]
    client = TestClient(app)

    monkeypatch.setattr(server, "_AUTH_TOKEN", "")
    monkeypatch.setattr(server, "_AUTH_DISABLED", False)
    resp = client.get("/no-such-route")
    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith("application/problem+json")

    monkeypatch.setattr(server, "_AUTH_DISABLED", True)
    resp = client.get("/no-such-route")
    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["title"] == "Not Found"
