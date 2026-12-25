"""
FastAPI routers split out of server.py, one module per area.

Two rules every router module follows, and why:

1. **Never ``import server``.** The desktop shell launches the backend as
   ``python -u server.py`` (src-tauri/src/lib.rs), so the running module
   is ``__main__``, not ``server``. A router that imported ``server``
   would load a SECOND copy of the whole module: a second ``svc``, a
   second FastAPI app, a second run of every import-time side effect.
   The test suite imports the module as ``server``, so it would stay
   green while the shipped app split its state in two. server.py hands
   its own module object to :func:`bind` instead.

2. **Read shared state through** :func:`srv` **at call time.** ``svc``
   is replaced wholesale by tests (``isolated_server.svc = ...``) and
   about forty other module attributes are monkeypatched on ``server``.
   A router that bound one of them at import (``from server import svc``,
   or a module-level ``svc = ...``) would keep the old object and the
   patch would silently stop reaching the handler. Classes, constants
   and pure helpers from other packages are imported normally.

Routes are declared on a :class:`RouteTable`, not a FastAPI
``APIRouter``, and server.py calls ``routes.register(app)`` at the spot
those routes used to be registered. ``register`` replays the exact
``@app.get(path, **kwargs)`` calls server.py made before, so:

- ``app.routes`` keeps its order. Order matters: a path-parameter route
  answers for a literal one registered after it (see
  tests/test_route_shadowing.py).
- Registration is the same on every FastAPI version. ``include_router``
  is not: from about 0.16x it adds one opaque ``_IncludedRouter`` entry
  instead of copying routes into ``app.routes``, so the route-parity
  golden cannot see them. CI installs FastAPI unpinned while the shipped
  app pins an older release (constraints-*.txt), so the two would differ.

The same table records ``@routes.middleware("http")``,
``@routes.exception_handler(Exc)`` and ``@routes.on_event("startup")``
and replays them with the app's own decorators, in declaration order, so
the middleware stack keeps its order relative to ``app.add_middleware``
calls around the ``register`` call, and startup and shutdown hooks run
in the order they are declared.

Moved handlers are re-exported from server.py so ``server.<handler>``
keeps working for callers and tests.
"""

from __future__ import annotations

from types import ModuleType
import asyncio
from typing import Any, Callable, List, Optional, Tuple

_SERVER: Optional[ModuleType] = None


def bind(server_module: ModuleType) -> None:
    """Called once by server.py with ``sys.modules[__name__]``."""
    global _SERVER
    _SERVER = server_module


def srv() -> ModuleType:
    """The running server module, whatever name it was loaded under."""
    if _SERVER is None:
        raise RuntimeError(
            "routers used before server.py called routers.bind()")
    return _SERVER


async def edit_session(work: Callable[..., Any], *args: Any) -> Any:
    """Read, change and save a meeting (``work``) away from the event
    loop: its folder can be a cloud drive, and while that answers slowly
    the live transcript and the Stop button have to go on working.

    One edit at a time, so that two at once are both kept. Anything slow
    that is not the meeting's own file belongs outside."""
    def _run() -> Any:
        with srv()._SESSION_EDIT_LOCK:
            return work(*args)
    return await asyncio.to_thread(_run)


class RouteTable:
    """Records ``@routes.get(...)``-style declarations, plus
    ``@routes.middleware(...)``, ``@routes.exception_handler(...)`` and
    ``@routes.on_event(...)``, and replays them on the app, in
    declaration order, with the same arguments."""

    _METHODS = ("get", "post", "put", "patch", "delete", "websocket")

    def __init__(self) -> None:
        self._entries: List[Tuple[str, Any, dict, Callable[..., Any]]] = []
        self._registered = False

    def _decorator(self, method: str, path: str, kwargs: dict):
        def wrap(fn: Callable[..., Any]) -> Callable[..., Any]:
            self._entries.append((method, path, kwargs, fn))
            return fn
        return wrap

    def get(self, path: str, **kwargs: Any):
        return self._decorator("get", path, kwargs)

    def post(self, path: str, **kwargs: Any):
        return self._decorator("post", path, kwargs)

    def put(self, path: str, **kwargs: Any):
        return self._decorator("put", path, kwargs)

    def patch(self, path: str, **kwargs: Any):
        return self._decorator("patch", path, kwargs)

    def delete(self, path: str, **kwargs: Any):
        return self._decorator("delete", path, kwargs)

    def websocket(self, path: str, **kwargs: Any):
        return self._decorator("websocket", path, kwargs)

    def middleware(self, middleware_type: str):
        """Replayed as ``app.middleware(middleware_type)``."""
        return self._decorator("middleware", middleware_type, {})

    def exception_handler(self, exc_class_or_status_code: Any):
        """Replayed as ``app.exception_handler(exc_class_or_status_code)``."""
        return self._decorator(
            "exception_handler", exc_class_or_status_code, {})

    def on_event(self, event_type: str):
        """Replayed as ``app.on_event(event_type)``."""
        return self._decorator("on_event", event_type, {})

    @property
    def paths(self) -> List[Tuple[str, str]]:
        """The (method, path) of every recorded route; middleware,
        exception handlers and lifecycle hooks are not routes and are
        left out."""
        return [(m, p) for m, p, _, _ in self._entries if m in self._METHODS]

    def register(self, app: Any) -> None:
        """Add every recorded route to ``app``. Once only: a second call
        would register each route twice."""
        if self._registered:
            raise RuntimeError("RouteTable.register() called twice")
        self._registered = True
        for method, path, kwargs, fn in self._entries:
            getattr(app, method)(path, **kwargs)(fn)
