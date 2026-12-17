"""
scripts/move_routes.py, run against a small synthetic server.py.

The router split moves about 150 routes with this script, one area per
PR. This checks the properties each of those PRs relies on: the route
order is kept, handlers still see server.py state patched after the move,
moved names stay reachable as server.<name>, and the script refuses what
it cannot move safely.
"""

import shutil
import subprocess  # nosec B404 - fixed argv, runs this repo's own script
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "move_routes.py"
ROUTERS_INIT = REPO / "backend" / "routers" / "__init__.py"

SERVER = textwrap.dedent('''
    import sys
    from typing import Optional

    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel

    app = FastAPI()
    import routers as _routers
    _routers.bind(sys.modules[__name__])

    FACTOR = 2


    class Thing(BaseModel):
        name: str
        size: Optional[int] = None


    def _helper(x):
        return x * FACTOR


    @app.get("/other")
    def other():
        return {"ok": True}


    # Explains /things: this comment moves with the handler.
    @app.get("/things/{name}")
    def get_thing(name: str):
        """Look a thing up."""
        if name == "missing":
            raise HTTPException(status_code=404)
        return {"v": _helper(3)}


    @app.post("/things")
    def make_thing(req: Thing):
        # Says what the return line does.
        return {"name": req.name, "made_with": _helper(1)}


    @app.get("/tail")
    def tail():
        return {}
''')


def _backend(tmp_path: Path, server_src: str = SERVER) -> Path:
    backend = tmp_path / "backend"
    (backend / "routers").mkdir(parents=True)
    shutil.copy(ROUTERS_INIT, backend / "routers" / "__init__.py")
    (backend / "server.py").write_text(server_src, encoding="utf-8")
    return backend


def _move(backend: Path, area: str, pattern: str):
    return subprocess.run(  # nosec B603 - fixed argv, no shell
        [sys.executable, str(SCRIPT), area, pattern,
         "--backend", str(backend)],
        capture_output=True, text=True, timeout=60)


def _run(backend: Path, code: str) -> str:
    proc = subprocess.run(  # nosec B603 - fixed argv, no shell
        [sys.executable, "-c", textwrap.dedent(code)], cwd=str(backend),
        capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


PROBE = '''
    import sys
    sys.path.insert(0, ".")
    import server
    from fastapi.testclient import TestClient
    order = [r.path for r in server.app.routes if r.path in
             ("/other", "/things/{name}", "/things", "/tail")]
    c = TestClient(server.app)
    before = c.get("/things/x").json()["v"]
    server._helper = lambda x: -x   # a test patching server.py after import
    after = c.get("/things/x").json()["v"]
    made = c.post("/things", json={"name": "n"}).json()
    missing = c.get("/things/missing").status_code
    print(order, before, after, made, missing,
          server.get_thing.__name__, server.Thing.__name__)
'''


def test_a_move_keeps_order_behaviour_and_patchability(tmp_path):
    backend = _backend(tmp_path)
    original = _run(backend, PROBE)

    proc = _move(backend, "things", r"^/things(/|$)")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    moved = (backend / "routers" / "things.py").read_text()
    assert "# Explains /things" in moved
    assert "    _helper = srv()._helper\n" in moved
    # With no docstring, the preamble goes above the first statement's
    # comment, which stays next to the line it describes.
    assert ("    _helper = srv()._helper\n"
            "    # Says what the return line does.\n"
            "    return {") in moved
    assert "class Thing(BaseModel)" in moved
    server_src = (backend / "server.py").read_text()
    assert "def get_thing" not in server_src
    assert "_things_routes.register(app)" in server_src

    assert _run(backend, PROBE) == original
    assert "-3" in original  # the patch reached the handler


def test_it_refuses_routes_that_are_not_contiguous(tmp_path):
    backend = _backend(tmp_path)
    proc = _move(backend, "ends", r"^/(other|tail)$")
    assert proc.returncode != 0
    assert "not contiguous" in proc.stderr
    assert not (backend / "routers" / "ends.py").exists()
    assert (backend / "server.py").read_text() == SERVER


_BUMP = "\n\ndef _bump():\n    global FACTOR\n    FACTOR += 1\n"


@pytest.mark.parametrize("body, extra, why", [
    # The handler itself rebinds a server.py global.
    ("    global FACTOR\n    FACTOR = 3\n    return {}\n", "",
     "global statement"),
    # The handler reads a global that other server.py code reassigns:
    # a snapshot taken at the start of the call could go stale.
    ("    return {'v': FACTOR}\n", _BUMP, "reassigns"),
])
def test_it_refuses_what_a_call_time_snapshot_would_break(
        tmp_path, body, extra, why):
    src = SERVER.replace(
        '@app.get("/tail")\ndef tail():\n    return {}\n',
        '@app.get("/tail")\ndef tail():\n' + body) + extra
    assert src != SERVER
    backend = _backend(tmp_path, src)
    proc = _move(backend, "tail", r"^/tail$")
    assert proc.returncode != 0 and why in proc.stderr, proc.stderr
    assert (backend / "server.py").read_text() == src
