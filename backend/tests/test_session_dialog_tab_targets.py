"""Every deep link into a meeting's details must name a tab that exists.

Field report 2026-08-27: two of the three lists under Insights, Open
Loops asked for tabs the details do not have, and opened a meeting with
a full row of tabs and a completely blank body.

The type checker is the first guard: `OpenMeeting` in
src/lib/meeting-tabs.ts only takes a tab from MEETING_TABS, and the
details have to provide every one of them. What it cannot see is a view
that declares its own, looser type for the same callback, which is how
the wrong names got in. So this reads the names every caller passes, and
the types they declare.
"""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"

_CALL_RE = re.compile(
    r"onOpenSession\(\s*[^,()]+(?:\([^()]*\))?[^,()]*,\s*[\"']([a-z_]+)[\"']")


def _tabs() -> set:
    text = (SRC / "lib" / "meeting-tabs.ts").read_text(encoding="utf-8")
    names = re.search(r"MEETING_TABS = \[(.*?)\]", text, re.S)
    return set(re.findall(r'"([a-z]+)"', names.group(1)))


def _sources():
    return [(p.relative_to(SRC).as_posix(), p.read_text(encoding="utf-8"))
            for p in sorted(SRC.rglob("*.ts*"))]


def test_every_deep_link_names_a_tab_that_exists():
    tabs = _tabs()
    calls = [(f, tab) for f, text in _sources() for tab in _CALL_RE.findall(text)]
    # Guard the guard: a pattern that stops matching passes everything.
    assert "overview" in tabs and len(tabs) >= 5, tabs
    assert calls, "no onOpenSession(id, tab) call found"
    assert not [c for c in calls if c[1] not in tabs], (calls, sorted(tabs))


def test_no_view_loosens_the_type_of_a_deep_link():
    declared = [(f, kind) for f, text in _sources()
                for kind in re.findall(r"onOpenSession\??: ([^;}]+)", text)]
    assert declared
    assert not [d for d in declared if d[1].strip() != "OpenMeeting"], declared
    # The other way to write one: onOpenSession(id: string, tab?: string): void
    assert not [f for f, text in _sources()
                if re.search(r"onOpenSession\??\([^()]*\w\??:[^()]*\)\s*:", text)]
