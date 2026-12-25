"""Which sessions this process is working on right now.

A session's capture files look the same on disk whether a recording is
running, waiting to finalize, being finalized, or was abandoned by a
crash. Crash recovery has to tell those apart before it merges or
deletes anything, and only the process doing the work knows.

Kept here, not on RecordingService: saving Settings builds a new
RecordingService, and a finalize started by the old one must still count.
"""

from __future__ import annotations

import threading
import time
from typing import Dict, Optional, Set

#: How long a finished session stays listed. Its final state is written to
#: disk a moment after the work ends; until then the JSON still says
#: "finalizing", which is what a recovery sweep takes for a crash.
GRACE_S = 120.0

_lock = threading.Lock()
#: session_id -> None while busy, or the monotonic time the work ended.
_sessions: Dict[str, Optional[float]] = {}


def mark_busy(session_id: str) -> None:
    """This process is recording or finalizing ``session_id``."""
    with _lock:
        _sessions[session_id] = None


def mark_done(session_id: str) -> None:
    """The work on ``session_id`` has ended, however it ended."""
    now = time.monotonic()
    with _lock:
        _sessions[session_id] = now
        for sid in [s for s, ended in _sessions.items()
                    if ended is not None and now - ended > GRACE_S]:
            del _sessions[sid]


def busy_session_ids() -> Set[str]:
    """Sessions whose files must be left alone."""
    now = time.monotonic()
    with _lock:
        return {sid for sid, ended in _sessions.items()
                if ended is None or now - ended <= GRACE_S}
