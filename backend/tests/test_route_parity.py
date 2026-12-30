"""
Route-parity guard.

The app has 163 routes spread over backend/routers/*, replayed onto one
FastAPI app in a fixed order. This guard imports the app headlessly and
compares it with two committed goldens:

  * route_table.golden.json — every route, IN REGISTRATION ORDER, with
    its methods, handler name, status code, tags, schema visibility and
    response model.
  * openapi.golden.json — every path's parameters, request body and
    responses, and every model, without the prose.

So a refactor that drops, renames, re-methods, reorders or reshapes a
route fails here, and each kind of drift fails its own test with a
message that names the routes involved.

The goldens are regenerated only when routes are deliberately changed:

    python scripts/refresh_route_golden.py

What they record, and why order is part of the contract, is documented
in tests/_route_golden.py. A red diff on a refactor PR means the API
moved — not that the golden is stale.
"""

import json
from collections import Counter

from _app_import import import_app, route_table
from _route_golden import (
    OPENAPI_GOLDEN, REFRESH_HINT, ROUTE_GOLDEN, load, openapi_contract,
    route_rows,
)


def _key(row):
    return (row["path"], tuple(row["methods"]))


def test_app_imports_headlessly():
    app = import_app()
    assert app is not None
    assert len(route_table(app)) > 100  # sanity: full table, not a stub


def test_route_table_matches_golden():
    """Nothing lost, nothing added, nothing registered twice."""
    current = Counter(_key(r) for r in route_rows(import_app()))
    golden = Counter(_key(r) for r in load(ROUTE_GOLDEN))
    missing = sorted((golden - current).elements())
    added = sorted((current - golden).elements())
    assert not missing and not added, (
        f"Route table drifted from golden.\n"
        f"  MISSING (in golden, not in app): {missing}\n"
        f"  ADDED   (in app, not in golden): {added}\n"
        f"{REFRESH_HINT}"
    )


def test_route_attributes_match_golden():
    """Same path and methods, different handler name, status code, tags,
    schema visibility or response model: the route is still there, but
    what answers it — or what it promises — changed."""
    current = {_key(r): r for r in route_rows(import_app())}
    changed = []
    for want in load(ROUTE_GOLDEN):
        got = current.get(_key(want))
        if got is None:
            continue  # reported by test_route_table_matches_golden
        diff = {k: (want[k], got.get(k)) for k in want if got.get(k) != want[k]}
        if diff:
            changed.append((want["path"], want["methods"], diff))
    assert not changed, (
        "Route attributes drifted from golden (golden value, app value):\n"
        + "\n".join(f"  {m} {p}: {d}" for p, m, d in changed)
        + f"\n{REFRESH_HINT}"
    )


def test_route_order_matches_golden():
    """Registration order is the order Starlette tries routes in, and
    the first match answers. Two routes swapping places is invisible to
    a sorted comparison and can still change which handler runs."""
    current = [_key(r) for r in route_rows(import_app())]
    golden = [_key(r) for r in load(ROUTE_GOLDEN)]
    if sorted(current) != sorted(golden):
        return  # a different set of routes: the table test reports it
    first = next((i for i, (a, b) in enumerate(zip(current, golden))
                  if a != b), None)
    moved = [k for k in golden
             if current.index(k) != golden.index(k)]
    assert first is None, (
        f"Route order drifted from golden: {len(moved)} route(s) sit at a "
        f"different position.\n"
        f"  first difference at position {first}:\n"
        f"    golden: {golden[first]}\n"
        f"    app:    {current[first]}\n"
        f"A reorder is only safe when no moved route can match another "
        f"moved route's URLs (test_route_shadowing.py checks that).\n"
        f"{REFRESH_HINT}"
    )


def test_openapi_contract_matches_golden():
    """Parameters, request bodies, responses and models. A renamed
    field or a parameter that became required changes no route row, and
    every client that sends the old shape breaks."""
    current = openapi_contract(import_app())
    golden = load(OPENAPI_GOLDEN)

    def drift(kind):
        got, want = current[kind], golden[kind]
        return {
            "removed": sorted(set(want) - set(got)),
            "added": sorted(set(got) - set(want)),
            "changed": sorted(k for k in set(got) & set(want)
                              if got[k] != want[k]),
        }

    report = {kind: {k: v for k, v in drift(kind).items() if v}
              for kind in ("paths", "schemas")}
    report = {k: v for k, v in report.items() if v}
    assert not report, (
        "The API contract drifted from openapi.golden.json:\n"
        + json.dumps(report, indent=2)
        + f"\n{REFRESH_HINT}"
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
