"""Process-wide serialization + CPU-priority hint for finalize work.

Field data (2026-08): with echo cancellation enabled, finalize_audio.py
(WAV merge, multi-threaded resamplers, AEC cross-correlation) takes
192-278s — roughly 40x its pre-AEC cost of 3-15s. That is a much wider
window in which a SECOND finalize can end up running at the same time:
a back-to-back meeting's stop racing this one, a bulk re-process/export
touching many sessions, or the startup orphan-recovery sweep in
services/recovery_service.py racing a stop_recording that happens right
after backend launch. Two finalizes contending for the same handful of
CPU cores as a still-in-progress LIVE recording means that recording
drops frames — the meeting that's actually happening loses to
background cleanup work for a meeting that already ended.

This module is the ONE gate for that. Every finalize call site routes
through it — see services/recording_service.py's stop_recording and
services/recovery_service.py's recover_orphans, which both spawn
utils/finalize_runner.py's child inside it. Do not add a second,
parallel gate for a new call site; import ``finalize_slot`` here
instead.

Two complementary protections:

  (a) ``finalize_slot()`` — a process-wide mutex. At most one finalize
      runs at a time; everything else waits. Callers surface the wait
      via their own state (see ``Session.finalize_status ==
      "queued"``) using the ``on_queued`` callback below — this module
      has no opinion on Session at all, keeping it a plain, cheap-to-
      import utility with no heavy dependencies.

  (b) ``below_normal_priority_kwargs()`` — even the ONE finalize that's
      allowed to run should never be able to outrank a live recording's
      capture thread for CPU. This asks the OS scheduler to run the
      finalize child at below-normal priority. It is a hint, not a
      guarantee, and it degrades to normal priority (never a failure)
      on any platform/condition where the mechanism isn't available.
"""

from __future__ import annotations

import contextlib
import subprocess  # nosec B404 - only for a priority constant
import sys
import threading
from typing import Callable, Optional

# One process-wide slot. A plain Lock — not a Semaphore — because "at
# most one finalize at a time" is the entire contract; no call site
# should ever need more than 1, and a Lock makes double-acquire-by-the-
# same-thread (a bug) raise instead of silently deadlocking forever.
_lock = threading.Lock()


@contextlib.contextmanager
def finalize_slot(on_queued: Optional[Callable[[], None]] = None):
    """Block until the caller is the only finalize running process-wide.

    If the slot is already held by another finalize, ``on_queued()`` is
    invoked exactly once — best-effort, any exception it raises is
    swallowed — BEFORE this call blocks. Callers use that hook to flip
    their own persisted state to "queued" (see recording_service.py's
    ``_mark_queued``) so a concurrent reader sees the true reason for
    the delay instead of the request looking silently stuck.

    Usage::

        with finalize_slot(on_queued=mark_queued):
            # only one caller across the whole process is ever here
            run_the_actual_finalize_work()
    """
    acquired = _lock.acquire(blocking=False)
    if not acquired:
        if on_queued is not None:
            try:
                on_queued()
            except Exception:
                pass
        _lock.acquire(blocking=True)
    try:
        yield
    finally:
        _lock.release()


def finalize_running() -> bool:
    """Whether a recording is being finished right now."""
    return _lock.locked()


def below_normal_priority_kwargs() -> dict:
    """Extra ``subprocess.run`` kwargs that ask the OS scheduler to run
    the finalize child at below-normal CPU priority, so a live
    recording's capture thread always wins contention for cores over a
    background finalize.

    Windows only: ``creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS``.
    On macOS and Linux this returns ``{}`` and the child lowers its own
    priority instead (``finalize_audio.py --nice``). It used to return a
    ``preexec_fn``, which forces a plain ``fork()`` and runs Python in
    the child before ``exec``. The backend has CoreAudio, PyObjC and
    PyTorch threads, and a lock one of them held at the moment of the
    fork stays locked in the child for ever: the child never reaches
    ``exec``, and the finalize slot is never released.

    Callers should be ready for the spawn itself to reject the flag (see
    utils/finalize_runner.py's retry): a priority hint must never stop a
    finalize from running.
    """
    if sys.platform.startswith("win"):
        creationflag = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", None)
        if creationflag is not None:
            return {"creationflags": creationflag}
    return {}
