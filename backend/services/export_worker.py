"""Background export worker + network-folder resolution for sessions.

Why this exists (field repro 2026-07-09, session B677ED80): the
per-client Designated Folder export used to run SYNCHRONOUSLY on the
stop/process path. With the folder on a cloud-stream mount (Google
Drive `G:\\`), the WAV copy blocked on the sync filter driver, the
backend went unresponsive, the Tauri watchdog killed + respawned it,
and the UI showed "failed to fetch" storms — occasionally costing
recordings. The rule that fell out of that incident:

    The record → finalize → process path NEVER touches a network
    folder. Network copies happen here, in the background, with
    retries, best-effort.

Folder resolution ("by the correct client"):

    1. The client's explicit Designated Folder, when configured.
    2. `<cloud_mirror_dir>/<client name>/` when the global mirror root
       is set and the session has a client.
    3. `<cloud_mirror_dir>/Unfiled/` when the mirror root is set but
       the session has no client tag.
    4. None → no export (no mirror root, no designated folder).

The worker is a single daemon thread draining a queue, so exports are
serialized (no two jobs mutate the same session JSON concurrently) and
a stalled network write delays only other exports — never the app.
"""

from __future__ import annotations

import queue
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

from utils.logger import get_logger

logger = get_logger(__name__)

# Retry schedule for a failed export job. Cloud-stream mounts fail
# transiently (sync client busy, token refresh, brief offline); a few
# spaced retries recover most of those. After the last attempt the job
# is dropped with a loud log — the next artifact-producing step (or a
# manual re-export) will enqueue the session again.
_RETRY_DELAYS_S = (5.0, 30.0, 120.0)

_INVALID_FOLDER_CHARS = '<>:"/\\|?*'

# Windows refuses to create a directory named after a reserved DOS
# device, with or without an extension (CON, NUL, COM1…). A client
# acronym that happens to match would make every mkdir/copy fail and
# the session silently never mirror; suffix such names to dodge it.
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_folder_name(name: str) -> str:
    """Make a client name safe to use as a single folder component.
    Windows-reserved characters are replaced, edges trimmed of dots and
    spaces (Explorer refuses trailing dots), and reserved DOS device
    names are suffixed. Falls back to 'Unfiled' when nothing survivable
    remains."""
    cleaned = "".join(
        ("-" if c in _INVALID_FOLDER_CHARS or ord(c) < 32 else c)
        for c in (name or "")
    ).strip(" .")
    if not cleaned:
        return "Unfiled"
    # A reserved device name is matched case-insensitively and ignoring
    # any extension (CON, con, CON.txt all collide).
    if cleaned.split(".")[0].upper() in _WINDOWS_RESERVED:
        cleaned = f"{cleaned}_"
    return cleaned


def resolve_export_folder(
    explicit_folder: str,
    client: str,
    mirror_root: str,
) -> Optional[str]:
    """Apply the resolution order documented in the module docstring.
    Returns the target directory as a string, or None for "don't
    export". Pure — no filesystem access — so it's trivially testable
    and never blocks."""
    if explicit_folder and explicit_folder.strip():
        return explicit_folder.strip()
    root = (mirror_root or "").strip()
    if not root:
        return None
    from pathlib import Path
    return str(Path(root) / sanitize_folder_name(client))


class ExportWorker:
    """Single background thread that runs export jobs off the hot path.

    ``do_export`` is injected: ``(session_id: str, copy_audio: bool) ->
    None``. It's expected to re-load the session fresh from disk (the
    enqueue-er's in-memory object may be stale by the time the job
    runs) and to raise on failure so the retry schedule applies.
    """

    def __init__(self, do_export: Callable[[str, bool], None]):
        self._do_export = do_export
        # Queue items are (session_id, copy_audio, attempt). Retries are
        # re-queued (not re-slept-on the worker) so one failing job can't
        # head-of-line-block every other session's export.
        self._q: "queue.Queue[tuple[str, bool, int]]" = queue.Queue()
        # Coalesce NEW enqueues on session_id → OR'd copy_audio. Cleared
        # at DEQUEUE, so a re-enqueue arriving while a job runs schedules
        # a fresh export of the newer artifacts instead of being dropped.
        self._pending: dict[str, bool] = {}
        # Sessions accepted and not yet finished — queued, mid-copy, OR
        # waiting out a retry delay. Distinct from the queue depth,
        # which drops to zero during a backoff window even though the
        # export has not happened; see pending_count.
        self._outstanding = 0
        # Monotonic time the backlog last went 0 -> non-zero, cleared
        # when it drains. Callers that yield to the exporter need to
        # bound how long they will do so: a session that can never
        # export would otherwise hold a backlog open forever and switch
        # those callers off permanently.
        self._pending_since: Optional[float] = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(
            target=self._run, name="export-worker", daemon=True)
        self._thread.start()

    def enqueue(self, session_id: str, copy_audio: bool = False) -> None:
        """Queue a session for export. Never blocks, never raises. A new
        enqueue for a session already pending ORs its copy_audio flag in
        (copy_audio=True is a superset export) rather than adding a
        redundant second job."""
        with self._lock:
            if session_id in self._pending:
                self._pending[session_id] = (
                    self._pending[session_id] or copy_audio)
                return
            self._pending[session_id] = copy_audio
            if self._outstanding == 0:
                self._pending_since = time.monotonic()
            self._outstanding += 1
        self._q.put((session_id, copy_audio, 0))

    def pending_count(self) -> int:
        """How many sessions are still owed a copy.

        Counts a job that is queued, one that is mid-copy, and one
        sitting in retry backoff — the last of which is invisible in the
        queue, because a retry is scheduled on a timer and only lands
        back in the queue when the delay expires. A caller asking "is
        the exporter busy?" during that window would otherwise be told
        no while a session it is actively retrying goes uncopied, which
        is this repo's recurring defect shape: work that could not be
        delivered rendering as no work pending.
        """
        with self._lock:
            return self._outstanding

    def queued_count(self) -> int:
        """Queue depth only — jobs waiting for the worker thread to pick
        them up. Diagnostics and tests; callers deciding whether to
        yield to the exporter want pending_count."""
        return self._q.qsize()

    def _run(self) -> None:
        while True:
            session_id, copy_audio, attempt = self._q.get()
            try:
                if attempt == 0:
                    # Clear the coalescing slot at dequeue and pick up any
                    # copy_audio flag OR'd in since it was queued.
                    with self._lock:
                        copy_audio = self._pending.pop(session_id, copy_audio)
                self._attempt_once(session_id, copy_audio, attempt)
            finally:
                self._q.task_done()

    def _attempt_once(self, session_id: str, copy_audio: bool,
                      attempt: int) -> None:
        try:
            self._do_export(session_id, copy_audio)
        except Exception as e:
            if attempt < len(_RETRY_DELAYS_S):
                delay = _RETRY_DELAYS_S[attempt]
                logger.warning(
                    f"Export of session {session_id} failed "
                    f"(attempt {attempt + 1}): {e} — retrying in "
                    f"{delay:.0f}s")
                # Re-queue after the delay WITHOUT blocking the worker, so
                # a dead mount can't stall every other session's export.
                t = threading.Timer(
                    delay, self._q.put,
                    args=((session_id, copy_audio, attempt + 1),))
                t.daemon = True
                t.start()
                # Still owed a copy — deliberately NOT retired here, so
                # pending_count keeps reporting it through the backoff.
                return
            logger.error(
                f"Export of session {session_id} failed after "
                f"{attempt + 1} attempts: {e} — giving up")
        # Delivered, or abandoned after the last retry. Either way the
        # worker owes this session nothing further; a give-up that kept
        # counting would wedge every caller that waits on an idle queue.
        self._retire(session_id)

    def pending_since(self) -> Optional[float]:
        """Monotonic time the current backlog started, or None when the
        worker is idle. Used to bound how long another background job
        will stand aside for exports — see server._auto_index_busy."""
        with self._lock:
            return self._pending_since

    def _retire(self, session_id: str) -> None:
        with self._lock:
            if self._outstanding > 0:
                self._outstanding -= 1
            if self._outstanding == 0:
                # Timed from its own start, never from an hours-old one.
                self._pending_since = None


class HubPushWorker:
    """Single daemon thread pushing processed meeting outcomes to AI Context Hub.

    Built like ExportWorker: never blocks record -> finalize -> process,
    coalesces pending pushes per session_id, retries only on HubTransient,
    and drops on HubBindingBroken / HubPermanent. A meeting queued again
    while a retry of it waits starts over, and that retry is dropped.

    ``do_push`` returns what kept part of the meeting from the hub, or
    nothing. Sending all past meetings is a run (``start_run``), and
    ``progress`` says how far it has got.
    """

    def __init__(self, do_push: Callable[[str], object]):
        self._do_push = do_push
        self._open: set[str] = set()        # of the run, not settled yet
        self._waiting: set[str] = set()     # of those, to be tried again
        self._failed: dict[str, str] = {}   # session_id -> why
        self._total = 0
        self._finished_at: Optional[str] = None
        # (session_id, attempt, which queueing of that meeting this is)
        self._q: "queue.Queue[tuple[str, int, int]]" = queue.Queue()
        self._pending: set[str] = set()
        self._queued: dict[str, int] = {}   # session_id -> its latest one
        self._lock = threading.Lock()
        self._thread = threading.Thread(
            target=self._run, name="hub-push-worker", daemon=True
        )
        self._thread.start()

    def enqueue(self, session_id: str) -> None:
        """Queue one processed session for Context Hub sync. Never raises."""
        try:
            if not (session_id or "").strip():
                return
            with self._lock:
                self._queue(session_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"context hub push enqueue failed: {e}")

    def _queue(self, session_id: str) -> None:
        """With the lock held."""
        if session_id in self._pending:
            return
        self._pending.add(session_id)
        nth = self._queued.get(session_id, 0) + 1
        self._queued[session_id] = nth
        self._q.put((session_id, 0, nth))

    def start_run(self, session_ids: Iterable[str]) -> None:
        """Queue these meetings and count them. Takes the place of a run
        that is not finished: its meetings are still sent."""
        ids = [s for s in dict.fromkeys(session_ids) if (s or "").strip()]
        with self._lock:
            self._open, self._waiting, self._failed = set(ids), set(), {}
            self._total = len(ids)
            self._finished_at = None
            # At once: a push under way would otherwise count for the run.
            for session_id in ids:
                self._queue(session_id)

    def progress(self) -> dict:
        with self._lock:
            return {
                "total": self._total,
                "sent": self._total - len(self._open) - len(self._failed),
                "failed": [{"session_id": s, "reason": why}
                           for s, why in self._failed.items()],
                "waiting": len(self._waiting),
                "finished_at": self._finished_at,
            }

    def _settle(self, session_id: str, nth: int, problem: str) -> None:
        """A meeting of the run is through, with ``problem`` or without."""
        with self._lock:
            if self._queued[session_id] != nth:
                return   # queued again meanwhile: that push says how it went
            self._waiting.discard(session_id)
            if session_id in self._open:
                self._open.discard(session_id)
                if problem:
                    self._failed[session_id] = problem
                if not self._open:
                    self._finished_at = datetime.now(timezone.utc).isoformat()
            elif not problem:
                # It failed in the run and arrived after all.
                self._failed.pop(session_id, None)

    def _run(self) -> None:
        from services.hub_push_service import (
            HubBindingBroken,
            HubPermanent,
            HubTransient,
        )

        while True:
            session_id, attempt, nth = self._q.get()
            try:
                with self._lock:
                    if attempt == 0:
                        self._pending.discard(session_id)
                    elif self._queued[session_id] != nth:
                        continue
                problem: Optional[str] = None
                try:
                    problem = str(self._do_push(session_id) or "")
                except HubTransient as e:
                    if attempt < len(_RETRY_DELAYS_S):
                        with self._lock:
                            if (session_id in self._open
                                    and self._queued[session_id] == nth):
                                self._waiting.add(session_id)
                        delay = _RETRY_DELAYS_S[attempt]
                        logger.warning(
                            f"context hub push {session_id} transient failure "
                            f"(attempt {attempt + 1}): {e} — retrying in {delay:.0f}s"
                        )
                        t = threading.Timer(
                            delay, self._q.put,
                            args=((session_id, attempt + 1, nth),),
                        )
                        t.daemon = True
                        t.start()
                    else:
                        logger.error(
                            f"context hub push {session_id} failed after "
                            f"{attempt + 1} attempts: {e} — giving up"
                        )
                        problem = str(e)
                except HubBindingBroken as e:
                    problem = str(e)
                    logger.error(
                        f"context hub push {session_id}: binding broken ({e}) — "
                        f"not retrying; re-bind in Settings"
                    )
                except HubPermanent as e:
                    problem = str(e)
                    logger.error(
                        f"context hub push {session_id}: rejected ({e}) — not retrying"
                    )
                except Exception as e:  # noqa: BLE001
                    problem = f"unexpected error: {e}"
                    logger.error(
                        f"context hub push {session_id}: unexpected error: {e} — not retrying"
                    )
                if problem is not None:
                    self._settle(session_id, nth, problem)
            finally:
                self._q.task_done()
