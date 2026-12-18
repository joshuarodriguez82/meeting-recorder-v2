#!/usr/bin/env python3
"""Regenerate the route goldens the backend suite compares against.

    python scripts/refresh_route_golden.py           # rewrite both files
    python scripts/refresh_route_golden.py --check   # exit 1 if stale

Run it after deliberately adding, removing, reordering or reshaping a
route, then read the diff: every changed line is a change a client or
the request matcher can observe. What the two files record, and why
order is part of it, is documented in backend/tests/_route_golden.py.

Needs the same minimal environment as the backend suite (fastapi and
the test dependencies); the app is imported headlessly, without the
ML stack.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "backend" / "tests"))
sys.path.insert(0, str(REPO / "backend"))

from _app_import import import_app  # noqa: E402
import _route_golden as g  # noqa: E402


def main(argv: list) -> int:
    check = "--check" in argv
    app = import_app()
    wanted = {
        g.ROUTE_GOLDEN: g.dump_rows(g.route_rows(app)),
        g.OPENAPI_GOLDEN: g.dump_contract(g.openapi_contract(app)),
    }
    stale = [p for p, text in wanted.items()
             if not p.exists() or p.read_text(encoding="utf-8") != text]
    if check:
        for p in stale:
            print(f"stale: {p.relative_to(REPO)}")
        return 1 if stale else 0
    for p in stale:
        p.write_text(wanted[p], encoding="utf-8")
        print(f"wrote {p.relative_to(REPO)}")
    if not stale:
        print("goldens already up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
