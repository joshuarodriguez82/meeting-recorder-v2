"""
The rules routers/ depends on, checked rather than trusted.

See routers/__init__.py for why each rule exists. In short: the shipped
app runs server.py as __main__, tests patch names on the `server`
module, and the release zip only carries the directories zip-bundle.py
lists.
"""

import ast
import os
import subprocess  # nosec B404 - fixed argv, runs this repo's own module
import sys
import textwrap
from pathlib import Path

from _app_import import import_app

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
ROUTERS = BACKEND / "routers"


def _router_modules():
    return sorted(p for p in ROUTERS.glob("*.py"))


def test_no_router_imports_the_server_module():
    """`import server` in the shipped app loads a second copy of
    server.py (the running one is __main__)."""
    offenders = []
    for path in _router_modules():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(n == "server" or n.startswith("server.") for n in names):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, (
        "router modules must reach server.py through routers.srv(), "
        f"never by importing it: {offenders}")


def test_no_router_binds_svc_at_import():
    """Tests replace server.svc wholesale; a module-level `svc` in a
    router would keep the old object."""
    offenders = []
    for path in _router_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            targets = []
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = (node.targets if isinstance(node, ast.Assign)
                           else [node.target])
                names = [t.id for t in targets if isinstance(t, ast.Name)]
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.asname or a.name for a in node.names]
            else:
                continue
            if "svc" in names:
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, (
        f"read svc as srv().svc inside the handler: {offenders}")


def test_srv_is_the_module_the_tests_patch():
    import_app()
    import routers
    import server
    assert routers.srv() is server


def test_loading_server_py_as_main_never_imports_it_as_server():
    """The shipped launch, `python -u server.py`, simulated without
    starting uvicorn: load the file under another module name and check
    nothing pulled in a second copy named `server`."""
    script = textwrap.dedent(f"""
        import importlib.util, os, sys
        sys.path.insert(0, {str(BACKEND)!r})
        sys.path.insert(0, {str(BACKEND / "tests")!r})
        os.environ.setdefault("MEETING_RECORDER_SKIP_DEP_REPAIR", "1")
        from _app_import import _stub_optional_modules
        _stub_optional_modules()
        spec = importlib.util.spec_from_file_location(
            "mr_launched_as_main", {str(BACKEND / "server.py")!r})
        mod = importlib.util.module_from_spec(spec)
        sys.modules["mr_launched_as_main"] = mod
        spec.loader.exec_module(mod)
        import routers
        assert "server" not in sys.modules, "a second copy was imported"
        assert routers.srv() is mod, "routers bound to the wrong module"
        print("ok")
    """)
    env = dict(os.environ, MEETING_RECORDER_SKIP_DEP_REPAIR="1")
    proc = subprocess.run(  # nosec B603 - fixed argv, no shell
        [sys.executable, "-c", script], cwd=str(BACKEND), env=env,
        capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0 and proc.stdout.strip().endswith("ok"), (
        proc.stdout[-2000:] + proc.stderr[-4000:])


def _zip_bundle_include_dirs():
    tree = ast.parse((REPO / "zip-bundle.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "INCLUDE_DIRS"
                        for t in node.targets)):
            return set(ast.literal_eval(node.value))
    raise AssertionError("INCLUDE_DIRS not found in zip-bundle.py")


def test_every_backend_package_ships_in_the_release_zip():
    """zip-bundle.py lists backend directories by hand. A package that
    server.py imports but the list leaves out is missing from the
    shipped app, which then fails at boot with an ImportError."""
    not_shipped = {"tests", "__pycache__"}
    packages = {
        p.name for p in BACKEND.iterdir()
        if p.is_dir() and p.name not in not_shipped
        and not p.name.startswith(".") and any(p.rglob("*.py"))
    }
    missing = sorted(packages - _zip_bundle_include_dirs())
    assert not missing, (
        f"add these to INCLUDE_DIRS in zip-bundle.py: {missing}")


def test_route_table_records_and_replays_in_order():
    from fastapi import FastAPI
    from routers import RouteTable

    table = RouteTable()

    @table.get("/a/literal")
    def _lit():
        return {}

    @table.post("/a/{x}", status_code=201)
    def _param(x: str):
        return {}

    app = FastAPI()
    table.register(app)
    rows = [(r.path, sorted(r.methods)) for r in app.routes
            if r.path.startswith("/a/")]
    assert rows == [("/a/literal", ["GET"]), ("/a/{x}", ["POST"])]
    assert [r for r in app.routes if r.path == "/a/{x}"][0].status_code == 201


def test_router_modules_keep_no_state_of_their_own():
    """A router module holds imports, classes, functions and its one
    `routes = RouteTable()`, nothing else. Any other module-level name
    is a place to cache server.py state past the call that read it,
    which hides later monkeypatches and diverges from the live module.
    The Co-Pilot tests stay green with a runner frozen that way, so
    this is checked here instead."""
    offenders = []
    for path in _router_modules():
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom, ast.ClassDef,
                                 ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                continue  # docstring
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == "routes"
                    and isinstance(node.value, ast.Call)
                    and getattr(node.value.func, "id", "") == "RouteTable"):
                continue
            offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, (
        "router modules may only define imports, classes, functions and "
        f"`routes = RouteTable()`: {offenders}")


def test_route_table_replays_middleware_and_exception_handlers():
    from fastapi import FastAPI
    from routers import RouteTable

    table = RouteTable()

    @table.middleware("http")
    async def _mw(request, call_next):
        return await call_next(request)

    @table.exception_handler(KeyError)
    async def _on_key_error(request, exc):
        return None

    @table.get("/only-route")
    def _route():
        return {}

    app = FastAPI()
    table.register(app)
    assert [m.cls.__name__ for m in app.user_middleware] == ["BaseHTTPMiddleware"]
    assert app.exception_handlers[KeyError] is _on_key_error
    # paths lists routes only: middleware and handlers are not routes.
    assert table.paths == [("get", "/only-route")]


def test_route_table_replays_lifecycle_hooks_in_order():
    """on_event declarations are replayed with app.on_event, so hooks
    run in the order the module declares them."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import RouteTable

    table = RouteTable()
    ran = []

    @table.on_event("startup")
    async def _first():
        ran.append("first")

    @table.on_event("startup")
    def _second():
        ran.append("second")

    @table.on_event("shutdown")
    async def _last():
        ran.append("last")

    app = FastAPI()
    table.register(app)
    assert ran == []
    with TestClient(app):
        assert ran == ["first", "second"]
    assert ran == ["first", "second", "last"]
    assert table.paths == []


def _srv_reads(tree):
    """Every ``srv().<name>`` attribute read in a module."""
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Call)
                and getattr(node.value.func, "id", "") == "srv"):
            yield node.attr, node.lineno


def test_every_name_a_router_reads_from_server_exists():
    """A handler reads ``srv().<name>`` when it is CALLED, so a name
    that has gone from server.py (an import pruned as unused there, a
    helper renamed) breaks nothing until that one route or hook runs.
    The startup hook reads two dozen of them, and a miss there means
    the backend does not come up."""
    import_app()
    server = sys.modules["server"]
    missing = []
    for path in _router_modules():
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for name, lineno in _srv_reads(tree):
            if not hasattr(server, name):
                missing.append(f"{path.name}:{lineno} srv().{name}")
    assert not missing, f"server.py no longer defines: {missing}"


def test_server_py_declares_nothing_on_the_app_directly():
    """Routes, middleware, exception handlers and lifecycle hooks are
    declared in routers/ and replayed by a ``register(app)`` call.
    A handler decorated with ``@app.<something>`` in server.py would
    be the first step back to one file holding every route."""
    tree = ast.parse((BACKEND / "server.py").read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for deco in node.decorator_list:
            target = deco.func if isinstance(deco, ast.Call) else deco
            if (isinstance(target, ast.Attribute)
                    and getattr(target.value, "id", "") == "app"):
                offenders.append(f"{node.name} (line {node.lineno})")
    assert not offenders, (
        "declare these in a routers/ module on a RouteTable instead: "
        f"{offenders}")
