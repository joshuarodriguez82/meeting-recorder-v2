"""
No route is unreachable because an earlier route swallows its URLs.

Starlette tries ``app.routes`` in order and the first match wins, so a
path-parameter route such as ``/sessions/{session_id}`` silently eats a
literal ``/sessions/diagnostics`` registered after it. The request 404s
as a missing session and nothing else notices: the route is still in the
table, so test_route_parity.py stays green.

test_route_parity.py pins this for three /sessions routes by name. This
test checks every pair, which the router split needs: moving a block of
routes into an APIRouter and including it changes where those routes sit
in ``app.routes``.
"""

import re

from _app_import import import_app

_PARAM = re.compile(r"{([^}:]+)(?::([^}]+))?}")


def _sample_url(path: str) -> str:
    """A concrete URL that only this route's own pattern is meant to
    serve: every parameter filled with a value no literal segment uses."""
    return _PARAM.sub(
        lambda m: "zz-sample/zz-more" if m.group(2) == "path" else "zz-sample",
        path)


def _api_routes(app):
    return [r for r in app.routes
            if getattr(r, "path", None) and getattr(r, "methods", None)
            and getattr(r, "path_regex", None) is not None]


def _ws_routes(app):
    return [r for r in app.routes
            if getattr(r, "path", None) and not getattr(r, "methods", None)
            and getattr(r, "path_regex", None) is not None
            and r.__class__.__name__.endswith("WebSocketRoute")]


def shadowed_routes(app) -> list:
    """[(later_route, earlier_route_that_wins), ...] for every route that
    an earlier route with an overlapping method (or WebSocket path) would
    answer instead, including duplicate same-path same-method routes."""
    routes = _api_routes(app)
    found = []
    for j, later in enumerate(routes):
        url = _sample_url(later.path)
        for earlier in routes[:j]:
            if not (set(earlier.methods) & set(later.methods)):
                continue
            if earlier.path_regex.match(url):
                found.append((f"{sorted(later.methods)} {later.path}",
                              earlier.path))
                break
    ws_routes = _ws_routes(app)
    for j, later in enumerate(ws_routes):
        url = _sample_url(later.path)
        for earlier in ws_routes[:j]:
            if earlier.path_regex.match(url):
                found.append((f"['WS'] {later.path}", earlier.path))
                break
    return found


def test_no_route_is_shadowed_by_an_earlier_one():
    shadowed = shadowed_routes(import_app())
    assert not shadowed, (
        "These routes are unreachable: an earlier route matches their "
        "URLs first. Register (or include) them before the route named "
        "on the right.\n" + "\n".join(f"  {a}  <- {b}" for a, b in shadowed))


def test_the_check_finds_the_bug_it_exists_for():
    """Without this, a broken _sample_url could pass vacuously."""
    from fastapi import FastAPI

    app = FastAPI()

    @app.get("/sessions/{session_id}")
    def _one(session_id: str):
        return {}

    @app.get("/sessions/diagnostics")
    def _two():
        return {}

    assert shadowed_routes(app) == [
        ("['GET'] /sessions/diagnostics", "/sessions/{session_id}")]
