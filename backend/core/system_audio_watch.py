"""When to reopen a system-audio stream that has stopped delivering.

WHY
---
Field data 2026-12-18 (macOS, ScreenCaptureKit): system audio arrived
for the first 496 s of a 1890 s recording and then stopped. The stream
had been created without a delegate, so macOS had no way to report the
stop; nothing was logged, nothing reopened it, and the microphone
recorded alone for the remaining 23 minutes. The only trace was the
sync-integrity line written after the meeting was over.

A stream can end for reasons the app does not control: the display
configuration changes, an audio device joins or leaves, the system
revokes the capture. So the capture is watched instead of trusted:

* macOS **reports** a stop  -> reopen at once;
* no block for ``stall_after_s`` while recording -> reopen (the stop
  was not reported, or the report was lost);
* a reopen that fails, or succeeds and still delivers nothing, is tried
  again with growing delays, for as long as the recording runs.

ScreenCaptureKit delivers buffers continuously, silence included (every
recording in the 2026-12 field logs has a system track as long as its
window with no gap filled), so "no block at all" means the stream is
gone, not that the meeting went quiet. If some machine does pause
delivery while nothing plays, the cost of being wrong is one cheap
reopen per retry delay, and the gap is written as silence either way
(core/loopback_gaps.py).

SHAPE
-----
Pure bookkeeping: no threads, no clock of its own, no audio API. The
caller passes ``now`` (monotonic seconds) and does the reopening.
``block`` runs on the audio queue, so it is a few comparisons under an
uncontended lock.
"""

from __future__ import annotations

import re
import threading
from typing import Optional, Sequence

#: Seconds without a single block before the stream is taken for dead.
STALL_AFTER_S = 10.0

#: Wait before each successive reopen attempt of one outage. The first
#: is immediate; the last value repeats for as long as the outage lasts.
RETRY_DELAYS_S = (0.0, 5.0, 15.0, 30.0, 60.0)


def reason_token(reason: Optional[str]) -> str:
    """A stop reason as the event log will keep it.

    events.jsonl accepts space-free tokens only (utils/events.py), so
    the sentence macOS gives would be stored as "<redacted:not-a-token>"
    and the one fact the event exists to carry would be lost. The token
    is the part before the description — error domain and code — with
    whitespace joined: ``…SCStreamErrorDomain_-3821``. The full sentence
    stays in backend.log.
    """
    head = str(reason or "").split(": ", 1)[0]
    token = re.sub(r"[^A-Za-z0-9_.:+=\-]", "", re.sub(r"\s+", "_",
                                                      head.strip()))
    return token[-64:] or "stopped_by_system"


class StreamWatch:
    """Bookkeeping for one recording's system-audio stream."""

    def __init__(self, started_at: float,
                 stall_after_s: float = STALL_AFTER_S,
                 retry_delays_s: Sequence[float] = RETRY_DELAYS_S):
        self._stall_after_s = float(stall_after_s)
        self._delays = tuple(float(d) for d in retry_delays_s) or (0.0,)
        self._lock = threading.Lock()
        self._last_block_at = float(started_at)
        self._stop_reason: Optional[str] = None
        self._attempts = 0            # reopen attempts in this outage
        self._not_before = 0.0        # earliest time of the next attempt
        self._opening_at: Optional[float] = None
        self._acting_on: Optional[str] = None   # the stop being reopened
        self._down = False            # known to be down, however briefly
        self._lost_s = 0.0            # outages that have ended
        #: Reopens that succeeded / attempts that failed, whole recording.
        self.restarts = 0
        self.failures = 0
        #: What macOS last said when it stopped the stream, if it said.
        self.last_stop_reason: Optional[str] = None

    # ── from the audio queue ─────────────────────────────────────────
    def block(self, now: float) -> None:
        """A block of audio arrived."""
        with self._lock:
            gap = now - self._last_block_at
            if self._out(gap):
                self._lost_s += max(0.0, gap)
            self._down = False
            self._attempts = 0
            self._not_before = 0.0
            self._last_block_at = now

    def stopped(self, reason: Optional[str]) -> None:
        """macOS reported that the stream ended."""
        text = (str(reason or "").strip() or "stopped by the system")[:200]
        with self._lock:
            self._stop_reason = text
            self.last_stop_reason = text
            self._down = True

    # ── from the watching thread ─────────────────────────────────────
    def due(self, now: float) -> Optional[str]:
        """Why the stream should be reopened now, or None."""
        with self._lock:
            if now < self._not_before:
                return None
            if self._stop_reason:
                return self._stop_reason
            silent = now - self._last_block_at
            if silent >= self._stall_after_s:
                return f"no system audio for {int(silent)} s"
            return None

    def opening(self, now: float) -> None:
        """A reopen is about to be attempted. Lets ``reopened`` tell a
        block the new stream delivered from one that came before it."""
        with self._lock:
            self._opening_at = now
            # From here a stop notice is about the new stream.
            self._acting_on, self._stop_reason = self._stop_reason, None
            self._down = True

    def reopened(self, now: float, ok: bool) -> None:
        """A reopen was attempted."""
        with self._lock:
            opening_at, self._opening_at = self._opening_at, None
            acting_on, self._acting_on = self._acting_on, None
            if ok:
                self.restarts += 1
                if opening_at is None:
                    self._stop_reason = None
                if (opening_at is not None
                        and self._last_block_at >= opening_at):
                    # The new stream delivered before its open returned.
                    # block() has already closed the outage; counting an
                    # attempt now would hold the next reopen back for a
                    # full window if this stream died straight away.
                    return
            else:
                self.failures += 1
                self._stop_reason = self._stop_reason or acting_on
            self._attempts += 1
            delay = self._delays[min(self._attempts, len(self._delays) - 1)]
            if ok and not self._stop_reason:
                # A new stream gets a full stall window to deliver its
                # first block before it is judged, unless macOS has
                # already ended that one too.
                delay = max(delay, self._stall_after_s)
            self._not_before = now + delay

    def lost_s(self, now: float) -> float:
        """Seconds of the recording with no system audio because the
        stream was down, an outage still open at ``now`` included."""
        with self._lock:
            open_gap = now - self._last_block_at
            return round(self._lost_s + (max(0.0, open_gap)
                                         if self._out(open_gap) else 0.0), 3)

    def _out(self, gap: float) -> bool:
        """Was the stream down during ``gap`` seconds without a block?
        A short gap counts only when the stream is known to have been."""
        return bool(self._down or self._attempts
                    or gap >= self._stall_after_s)
