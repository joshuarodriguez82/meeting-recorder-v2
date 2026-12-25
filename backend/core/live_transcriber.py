"""
Live transcription pipeline (dual-stream).

The recording service feeds two parallel sources into us:

  AudioCapture mic chunks      → recording_service → LiveTranscriber.push_audio
  AudioCapture loopback chunks → recording_service → LiveTranscriber.push_loopback
                                                              │
                                        buffered into two independent
                                        per-source buffers, chunked on
                                        SPEECH BOUNDARIES (VAD) — or, as
                                        a fallback, fixed non-overlapping
                                        15s windows
                                                              │
                                                              ▼
                                  one worker thread drains whichever
                                  buffer has a chunk ready first and
                                  runs faster-whisper on it
                                                              │
                                                              ▼
                                  segments tagged speaker="you" | "them",
                                  loopback segments additionally tagged
                                  speaker_label="Speaker N" | a known name
                                  fan out to every consumer queue
                                  (SSE clients drain via subscribe())

Why dual-stream instead of mixed:

  Whisper struggles with overlapping speakers and is biased toward the
  louder channel. The mic is typically much hotter than the OS loopback,
  so when we mixed them with a sum the loopback (everyone else on the
  call) got buried under the user's own voice and was effectively
  ignored. Transcribing the two sources independently fixes that AND
  gives us free speaker attribution for the live preview ("you" vs
  "them") with no diarization work.

Why one worker (not two):

  faster-whisper / CTranslate2 isn't documented thread-safe across
  concurrent transcribe() calls on the same model. A single worker that
  alternates between sources serializes inference for free without
  doubling memory by loading the model twice.

Why VAD-driven chunking (field report 2026-08-10, Zoom notetaker
parity):

  Fixed 15s windows meant a sentence spoken right after a window
  boundary sat in the buffer for up to 15 more seconds before its
  window filled and got transcribed — the live preview felt nothing
  like Zoom's notetaker, which shows text within a couple of seconds.
  core/vad.py's energy+zero-crossing detector finds utterance
  boundaries in each source's buffer; we flush a chunk as soon as we
  see a real pause after real speech, instead of waiting for a wall-
  clock timer. WINDOW_SECONDS / the fixed-window path stays in place
  as a fallback: `live_vad_enabled=False` (a Settings toggle) or a
  runtime VAD failure both fall back to it per source, so the live
  preview degrades to its old (slower but reliable) behavior rather
  than going silent. See `_SourceBuffer.try_vad_chunk` and
  `LiveTranscriber._try_drain_one`.

Why live speaker splitting happens on the SAME worker, after transcribe
returns (not a separate thread/queue):

  Embedding one short utterance with ECAPA is ~tens of milliseconds —
  cheap relative to the Whisper call that just ran on the same audio.
  Doing it inline on the worker thread, immediately after
  `_model.transcribe()` returns, keeps the single-worker /
  single-in-flight-model-call invariant simple: at any instant at most
  one of {faster-whisper, ECAPA} is running, on the same thread, so
  there's never a question of whether two model calls can overlap.
  A separate embedding queue would add a second thread whose failure
  modes (queue backlog, an embed racing a `reset()` on start()) would
  need their own reasoning for a win that isn't there — the inline cost
  is already small enough not to visibly delay the next chunk.

Caveats / known limitations:

- Fixed-window fallback still uses 15-second non-overlapping windows
  per source; boundary words occasionally split between two windows.
  Cosmetic, and only relevant when VAD is off or has failed.

- Per-source window timestamps advance by audio duration, not
  wallclock — so if loopback has a long quiet stretch (no system audio)
  its segment timestamps will drift behind wallclock until audio
  resumes. The UI displays segments in arrival order, so this is mostly
  invisible to the user, and the canonical post-stop transcript at
  /sessions/{id}/process uses the real audio timing.

- Model load is the caller's responsibility. If the engine isn't ready
  when push_audio fires, audio queues up but nothing transcribes until
  the engine arrives via the engine_provider closure.

- Live speaker labels ("Speaker 1", "Speaker 2", ...) are assigned per
  TRANSCRIBED CHUNK, not per individual Whisper sub-segment within that
  chunk. In VAD mode a chunk is usually one utterance from one speaker,
  so this is normally correct; on the fixed-window fallback (or a VAD
  chunk that happens to catch a fast back-and-forth) a chunk can contain
  more than one speaker's turns and they'll share a label until the
  next chunk. This is a live-preview approximation — the canonical
  post-stop transcript's pyannote diarization pass is unaffected and
  produces the authoritative per-turn speakers.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections import deque
from typing import Callable, Deque, List, NamedTuple, Optional

import numpy as np

from core.vad import find_utterances
from core import decode_options
from core.live_dedup import CrossStreamDeduper
from core.live_mic_bleed import MicBleedGate
from utils.logger import get_logger

logger = get_logger(__name__)


WINDOW_SECONDS = 15.0
TARGET_SR = 16000
# Min remaining audio at stop time before we bother running Whisper on
# the tail. Sub-second tails are typically silence + a fade-out and
# produce empty segments.
MIN_TAIL_SECONDS = 1.0

# ── VAD-driven chunking (field report 2026-08-10) ───────────────────
#
# Trailing silence required after detected speech before we consider an
# utterance "closed" and safe to flush. Long enough that a natural
# breath mid-sentence doesn't trigger a premature cut; short enough that
# the user isn't waiting long after they actually stop talking.
VAD_TRAILING_SILENCE_S = 0.4
# Minimum total speech accumulated in the buffer before we'll flush
# early on trailing silence. Below this we keep buffering even after a
# pause — avoids firing off a Whisper call for a single "yeah".
VAD_MIN_SPEECH_S = 0.6
# Hard ceiling: force a flush regardless of VAD state once a source's
# buffer reaches this many seconds, so a continuous talker who never
# pauses long enough to close an utterance still gets published
# incrementally instead of waiting indefinitely.
VAD_HARD_CEILING_S = 8.0
# Audio kept before the first detected utterance in a flushed chunk, so
# the first phoneme of a fast talker isn't clipped by the VAD boundary.
VAD_PRE_ROLL_S = 0.2

# ── Keeping both streams on the recording's clock ───────────────────
#
# A silence reported by the capture (skip()) that is shorter than this is
# put into the buffer as zeros: it is a pause inside a turn. A longer one
# ends the turn, and only moves the clock.
GAP_ENDS_TURN_S = 1.0
# A stream that has delivered nothing for this long is not in the middle
# of a sentence. Windows system audio stops arriving the moment nothing
# plays, so the last thing said never gets the trailing silence that
# closes an utterance, and used to stay unshown until the far end spoke
# again.
STREAM_IDLE_S = 1.0
# How far apart the two streams' first blocks must be before the later
# one's clock is moved. Below this it is ordinary start-up jitter.
MIN_START_OFFSET_S = 0.2
# Untranscribed audio held per stream, and what is kept when that is
# exceeded. Reached when transcription cannot keep up (CPU, a large
# model): the oldest audio goes, so the preview stays near the present
# and the process does not grow by hundreds of MB an hour. The recording
# itself is unaffected.
MAX_BACKLOG_S = 120.0
KEEP_BACKLOG_S = 60.0

# Speaker labels published on each segment. The frontend uses them to
# render a "You" / "Them" / "Room" badge. Stable string constants so
# the JSON contract with the frontend is explicit.
SPEAKER_YOU = "you"

#: Published segments kept for the co-pilot and the Recap button.
HISTORY_MAX_SEGMENTS = 20000
SPEAKER_THEM = "them"
# Conference-room recordings: mic captures multiple in-room speakers,
# no system-audio loopback. We use a single "room" label for the
# whole live preview; the post-stop pyannote pass splits the audio
# into proper SPEAKER_00/01/… for the canonical transcript.
SPEAKER_ROOM = "room"


class VadChunk(NamedTuple):
    """One VAD-driven chunk ready to hand to Whisper.

    `start_offset_s` / `consumed_s` are both relative to the source's
    `next_window_start` AT THE TIME try_vad_chunk() WAS CALLED (i.e.
    before the caller advances it) — see `_try_drain_one` for how the
    caller turns these into an absolute segment timestamp and the next
    `next_window_start`.
    """
    audio: np.ndarray
    # Seconds from the old next_window_start to `audio`'s first sample
    # (i.e. how much leading silence before the pre-roll point was
    # discarded, NOT retained in the buffer).
    start_offset_s: float
    # Seconds to advance next_window_start by — covers the discarded
    # leading silence AND the emitted audio, i.e. everything removed
    # from the buffer this call.
    consumed_s: float


class _Run:
    """Audio that arrived without a break, and the silence after it."""

    __slots__ = ("chunks", "samples", "gap")

    def __init__(self) -> None:
        self.chunks: Deque[np.ndarray] = deque()
        self.samples = 0
        #: Silent samples that follow; None while audio may still be added.
        self.gap: Optional[int] = None

    def append(self, block: np.ndarray) -> None:
        self.chunks.append(block)
        self.samples += len(block)

    def peek(self, n: int) -> np.ndarray:
        """The first ``n`` samples, or all of them if there are fewer."""
        parts: List[np.ndarray] = []
        need = n
        for block in self.chunks:
            if need <= 0:
                break
            parts.append(block[:need])
            need -= len(parts[-1])
        if not parts:
            return np.zeros(0, dtype=np.float32)
        return parts[0] if len(parts) == 1 else np.concatenate(parts)

    def drop(self, n: int) -> None:
        """Remove the first ``n`` samples."""
        self.samples -= min(n, self.samples)
        while n > 0 and self.chunks:
            block = self.chunks[0]
            if len(block) > n:
                self.chunks[0] = block[n:]
                return
            self.chunks.popleft()
            n -= len(block)


class _SourceBuffer:
    """One independent audio buffer, keyed by speaker label.

    Owns its audio, its own clock (``next_window_start``) and its own
    lock. Doesn't run a worker — the parent LiveTranscriber drives a
    single shared worker that alternates between sources.

    Supports two chunking strategies, selected by `vad_enabled`:
      - VAD mode (default): `try_vad_chunk()` flushes on a detected
        speech boundary or the hard ceiling. See module docstring.
      - Fixed-window mode (fallback): `drain_window()` flushes exactly
        WINDOW_SECONDS of audio at a time, unconditionally — the
        original v1 behavior, used when VAD is disabled by settings or
        fails at runtime.
    `vad_enabled` is mutable so a runtime VAD failure can downgrade a
    single source to the fixed-window path for the rest of the
    recording without touching the other source or restarting anything.

    push() and skip() are called by the capture thread, and for the mic
    that is the audio driver's own callback: they must return at once.
    Everything else is called by the worker. The lock is therefore held
    only to move samples, never during speech detection.
    """

    def __init__(self, label: str, samplerate: int, vad_enabled: bool = True):
        self.label = label
        self.sr = samplerate
        self.vad_enabled = vad_enabled
        self.window_samples = int(samplerate * WINDOW_SECONDS)
        # Oldest first. The last run is always open (gap is None).
        self._runs: Deque[_Run] = deque([_Run()])
        self._chunk_samples = 0
        self._lock = threading.Lock()
        # Global timestamp where the next window/chunk starts, in
        # seconds since recording start. Whisper hands back
        # window-relative timings; we add this to get absolute timing
        # on every published segment. Only the worker moves it.
        self.next_window_start: float = 0.0
        # Samples shed by push(), for the worker to add to the clock, and
        # how often that happened, so the worker can tell that the audio
        # it was looking at is no longer at the front.
        self._shed_samples = 0
        self._shed_count = 0
        # Set once this stream's clock has been lined up with the other's
        # (LiveTranscriber._line_up).
        self.lined_up = False
        self._last_push_at = time.monotonic()
        self._push_count = 0

    def push(self, chunk: np.ndarray) -> None:
        if chunk.ndim > 1:
            chunk = chunk.mean(axis=1)
        block = np.ascontiguousarray(chunk, dtype=np.float32)
        shed = 0
        with self._lock:
            self._runs[-1].append(block)
            self._chunk_samples += len(block)
            self._last_push_at = time.monotonic()
            self._push_count += 1
            count, buffered = self._push_count, self._chunk_samples
            if self._chunk_samples > MAX_BACKLOG_S * self.sr:
                shed = self._shed_oldest()
        if shed:
            logger.warning(
                f"Live [{self.label}] transcription is behind: skipped "
                f"{shed / self.sr:.0f}s of the live preview. The recording "
                f"is complete.")
        if count % 200 == 0:
            logger.info(
                f"Live [{self.label}] chunks pushed: {count}, "
                f"buffer={buffered} samples")

    def skip(self, samples: int) -> None:
        """``samples`` of silence went by without being delivered."""
        if samples <= 0:
            return
        with self._lock:
            run = self._runs[-1]
            if samples < GAP_ENDS_TURN_S * self.sr:
                run.append(np.zeros(samples, dtype=np.float32))
                self._chunk_samples += samples
                return
            run.gap = samples
            self._runs.append(_Run())

    def _shed_oldest(self) -> int:
        """Drop audio from the front until KEEP_BACKLOG_S is left.
        Returns the samples of audio dropped. Caller holds the lock."""
        excess = self._chunk_samples - int(KEEP_BACKLOG_S * self.sr)
        dropped = 0
        while dropped < excess:
            run = self._runs[0]
            take = min(run.samples, excess - dropped)
            run.drop(take)
            dropped += take
            if run.samples == 0 and run.gap is not None:
                self._shed_samples += run.gap
                self._runs.popleft()
        self._chunk_samples -= dropped
        self._shed_samples += dropped
        self._shed_count += 1
        return dropped

    def _settle(self) -> _Run:
        """Move the clock over everything that is already gone from the
        front of the buffer, and return the run now at the front. Caller
        holds the lock."""
        moved = self._shed_samples
        self._shed_samples = 0
        while self._runs[0].samples == 0 and self._runs[0].gap is not None:
            moved += self._runs.popleft().gap or 0
        self.next_window_start += moved / self.sr
        return self._runs[0]

    def _take(self, run: _Run, samples: int) -> None:
        run.drop(samples)
        self._chunk_samples -= samples

    def drain_window(self) -> Optional[np.ndarray]:
        """Return the next full window if one's ready, else None. Shorter
        than a window when the stream went silent before filling it. The
        caller moves ``next_window_start`` past what it was given."""
        with self._lock:
            while True:
                run = self._settle()
                if run.gap is None and run.samples < self.window_samples:
                    return None
                window = run.peek(self.window_samples).copy()
                self._take(run, len(window))
                if len(window) >= MIN_TAIL_SECONDS * self.sr:
                    return window
                self.next_window_start += len(window) / self.sr

    def try_vad_chunk(self) -> Optional[VadChunk]:
        """VAD-driven chunk emission. Returns a ready-to-transcribe
        chunk, or None if nothing is ready yet (still waiting for
        trailing silence, or the buffer is empty/pure silence).

        Looks at no more than the hard ceiling at a time, so a chunk
        never grows past it however far behind the worker is.

        Never emits a chunk that is pure silence — if there is no
        detected speech at all by the hard ceiling, we drop it (a muted
        participant's dead air must not grow this buffer forever) rather
        than hand Whisper a clip with nothing in it, which tends to
        hallucinate text on silence.
        """
        ceiling_samples = int(self.sr * VAD_HARD_CEILING_S)
        pre_roll_samples = int(self.sr * VAD_PRE_ROLL_S)
        trailing_samples = int(self.sr * VAD_TRAILING_SILENCE_S)
        min_speech_samples = int(self.sr * VAD_MIN_SPEECH_S)
        while True:
            with self._lock:
                run = self._settle()
                if run.samples == 0:
                    return None
                audio = run.peek(ceiling_samples)
                # Nothing can follow this audio directly, so there is no
                # trailing silence to wait for.
                ended = run.samples == len(audio) and (
                    run.gap is not None
                    or time.monotonic() - self._last_push_at > STREAM_IDLE_S)
                shed_count = self._shed_count

            n = len(audio)
            utterances = find_utterances(audio, self.sr)
            full = n >= ceiling_samples
            chunk_start, chunk_end = 0, n
            if utterances:
                last_end = utterances[-1][1]
                closed = (
                    n - last_end >= trailing_samples
                    and sum(e - s for s, e in utterances)
                    >= min_speech_samples)
                if not (closed or full or ended):
                    return None
                chunk_start = max(0, utterances[0][0] - pre_roll_samples)
                chunk_end = min(n, last_end + trailing_samples)
            elif not (full or ended):
                return None

            with self._lock:
                if self._shed_count != shed_count:
                    # push() shed this audio while it was being looked at.
                    return None
                self._take(run, chunk_end)
                if not utterances:
                    logger.debug(
                        f"Live [{self.label}] dropped {n/self.sr:.1f}s "
                        f"of pure silence")
                    # The silence happened: the clock moves past it.
                    # Without this every later chunk on this stream was
                    # stamped earlier by the silence dropped so far —
                    # field log 2026-10-09, a 2-hour call: mic chunks
                    # ~40 minutes early by the end, which also put the
                    # mic-bleed check (core/live_mic_bleed) against the
                    # wrong stretch of system audio.
                    self.next_window_start += n / self.sr
                    continue

            return VadChunk(
                audio=audio[chunk_start:chunk_end].copy(),
                start_offset_s=chunk_start / self.sr,
                consumed_s=chunk_end / self.sr,
            )

    def drain_tail(self) -> Optional[np.ndarray]:
        """The next stretch of what is left at stop, or None once nothing
        worth transcribing remains. Call until None; the caller moves
        ``next_window_start`` past each stretch."""
        with self._lock:
            while True:
                run = self._settle()
                if run.samples == 0:
                    return None
                audio = run.peek(self.window_samples).copy()
                self._take(run, len(audio))
                if len(audio) >= MIN_TAIL_SECONDS * self.sr:
                    return audio
                self.next_window_start += len(audio) / self.sr


class LiveTranscriber:
    """Streams mic + loopback audio into two independent windowed
    transcription pipelines, fanning the segments out to subscribers."""

    def __init__(
        self,
        engine_provider: Callable[[], object],
        samplerate: int = TARGET_SR,
        speaker_tracker: Optional[object] = None,
    ):
        # Indirection so we can construct LiveTranscriber before models
        # have loaded. engine_provider() returns the current
        # TranscriptionEngine or None — checked on every window.
        self._engine_provider = engine_provider
        self._sr = samplerate
        self._mic = _SourceBuffer(SPEAKER_YOU, samplerate)
        self._loopback = _SourceBuffer(SPEAKER_THEM, samplerate)
        self._consumers: List[queue.Queue] = []
        self._consumers_lock = threading.Lock()
        self._running = False
        self._worker: Optional[threading.Thread] = None
        # Every published segment, so the co-pilot can read the last N
        # minutes and the Recap button the whole call, without an SSE
        # queue of their own. Bounded so a marathon can't grow it without
        # limit, but well past the 4-hour hard cap: a 2-hour, 12-person
        # call (field log 2026-10-09) published ~2,150 chunks of one or
        # more segments each, which the old 2,000 cap had already begun
        # to drop from the start — the part a recap needs most.
        self._history: Deque[dict] = deque(maxlen=HISTORY_MAX_SEGMENTS)
        self._history_lock = threading.Lock()
        # Optional core.live_speakers.LiveSpeakerTracker — splits the
        # loopback "them" bucket into "Speaker N" / known display names.
        # None (the default) means the feature degrades to v1 behavior:
        # every loopback segment stays plain "them" with no
        # speaker_label field, and nothing about that path changes.
        # Typed as `object` here (not LiveSpeakerTracker) to avoid this
        # module importing core.live_speakers — and transitively
        # core.speaker_embeddings' lazy torch/speechbrain probe — at
        # import time; only `assign()` is ever called on it, duck-typed.
        self._speaker_tracker = speaker_tracker
        # Decode settings for the CURRENT recording, set in start().
        self._language: str = "en"
        self._initial_prompt: str = ""
        # Every published segment carries an id, so a later correction
        # can name it: a retraction (a duplicate heard by both streams,
        # core/live_dedup) or a relabel (two live speakers found to be
        # one person, core/live_speakers).
        self._next_id = 1
        self._deduper = CrossStreamDeduper()
        # Drops mic chunks that are the far end heard through speakers,
        # once the mic is shown to hear the call. core/live_mic_bleed.
        self._bleed = MicBleedGate(samplerate)
        self._bleed_announced = False
        # When the first block of either stream arrived: 0.0 on the
        # recording's clock.
        self._clock_t0: Optional[float] = None
        self._clock_lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def speaker_tracker(self) -> Optional[object]:
        """The live speaker tracker in use, or None."""
        return self._speaker_tracker

    def start(
        self,
        samplerate: int,
        conference_room_mode: bool = False,
        vad_enabled: bool = True,
        language: str = "en",
        initial_prompt: str = "",
    ) -> None:
        """Reset state and spawn the worker. Idempotent if already running.

        conference_room_mode flips the mic source's label from "you" to
        "room" so the live transcript UI doesn't tag every line with
        "You" when the mic is actually capturing multiple in-room
        speakers. The loopback buffer is still created so the existing
        on_loopback_chunk plumbing has somewhere to write — but no
        loopback chunks ever arrive in this mode (RecordingService
        passes output_device_index=None upstream), so the buffer stays
        empty and the loopback transcription pipeline is effectively
        a no-op.

        vad_enabled selects speech-boundary chunking (default) vs the
        legacy fixed-15s-window path — see the module docstring. Wired
        from Settings.live_vad_enabled by recording_service.py.

        language ("auto" or an ISO code) and initial_prompt (the
        glossary bias) are read when the recording starts. Before they
        existed the live path was hardcoded to English and
        got no glossary at all, so it mis-heard the very terms the
        glossary exists to correct while the batch transcript got them
        right — two transcripts of one meeting, disagreeing.
        """
        self._language = language or "en"
        self._initial_prompt = initial_prompt or ""
        if self._running:
            return
        self._sr = samplerate
        mic_label = SPEAKER_ROOM if conference_room_mode else SPEAKER_YOU
        self._mic = _SourceBuffer(mic_label, samplerate, vad_enabled=vad_enabled)
        self._loopback = _SourceBuffer(
            SPEAKER_THEM, samplerate, vad_enabled=vad_enabled)
        with self._history_lock:
            self._history.clear()
        self._deduper.reset()
        self._bleed = MicBleedGate(samplerate)
        self._bleed_announced = False
        self._clock_t0 = None
        if self._speaker_tracker is not None:
            # Fresh meeting, fresh speakers — "Speaker 1" from a
            # previous recording must not bleed into this one. Known
            # SpeakerProfile matches are unaffected (re-consulted live).
            try:
                self._speaker_tracker.reset()
            except Exception as e:
                logger.warning(f"Live speaker tracker reset failed: {e}")
        self._running = True
        # Snapshot per-recording objects so an exiting tail-flush worker
        # from a previous recording can never touch the next recording's
        # buffers or speaker tracker.
        mic_buf = self._mic
        lb_buf = self._loopback
        tracker = self._speaker_tracker
        self._worker = threading.Thread(
            target=self._run,
            args=(mic_buf, lb_buf, tracker),
            daemon=True,
            name="live-transcriber",
        )
        self._worker.start()
        logger.info(
            f"LiveTranscriber started — dual-stream, vad_enabled="
            f"{vad_enabled}, window={WINDOW_SECONDS}s (fallback), "
            f"sr={samplerate}Hz, samples_per_window={self._mic.window_samples}")

    def stop(self) -> None:
        """Stop accepting new audio and signal SSE clients with a None
        sentinel so they close their stream.

        We DO NOT block waiting for the worker thread to finish. The
        worker's `finally` block runs a tail flush — Whisper on the
        residual audio in both buffers — which can take 5-15 seconds
        on CPU. Blocking the recording-stop flow on that means the
        frontend's POST /recording/stop sees its fetch time out (Tauri's
        invoke timeout is shorter than indefinite browser fetch),
        showing "Failed to fetch" even though the file saves cleanly.
        Worse, the rest of stop_recording (close WAV, finalize merge,
        save session JSON) is delayed by the same amount.

        The tail flush is best-effort UI polish — the canonical
        post-stop transcript at /sessions/{id}/process produces the
        authoritative segments from the WAV file, so live tail segments
        that never get published are not a data-loss event. Letting the
        worker finish its Whisper call in the background and exit on
        its own is the right call.
        """
        if not self._running:
            return
        self._running = False
        # Drop the worker reference so a follow-up start() can spawn a
        # new one even if the previous tail-flush is still grinding.
        # The thread is daemon, so it can't block process exit.
        self._worker = None
        with self._consumers_lock:
            for q in self._consumers:
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass
            self._consumers.clear()
        logger.info(
            "LiveTranscriber stop signaled — worker will tail-flush in "
            "background and exit on its own")

    def push_audio(self, chunk: np.ndarray) -> None:
        """Append mic audio (mono float32 at self._sr) to the You buffer."""
        if not self._running:
            return
        self._mic.skip(self._line_up(self._mic))
        self._mic.push(chunk)

    def push_loopback(self, chunk: np.ndarray) -> None:
        """Append system-audio loopback (mono float32 at self._sr) to the
        Them buffer. Independent of the mic buffer — different timing,
        different transcription pass."""
        if not self._running:
            return
        self._skip_loopback(self._line_up(self._loopback))
        self._loopback.push(chunk)
        try:
            self._bleed.push_loopback(chunk)
        except Exception as e:
            logger.debug(f"Live mic-bleed timeline update failed: {e}")

    def skip_loopback(self, samples: int) -> None:
        """``samples`` of silence (at self._sr) belong between the last
        system-audio block and the next one, and were never delivered:
        Windows sends nothing while nothing plays, and a macOS stream
        that stopped leaves a hole until it is reopened. The recording
        writes silence there; without the same here the far end's clock
        fell behind the mic's by every quiet stretch so far, and its
        lines dropped out of the window the co-pilot reads."""
        if not self._running or not self._loopback.lined_up:
            # Before the first block there is nothing to be behind of:
            # _line_up places that one by the wall clock.
            return
        self._skip_loopback(samples)

    def _skip_loopback(self, samples: int) -> None:
        if samples <= 0:
            return
        self._loopback.skip(samples)
        try:
            self._bleed.skip(samples)
        except Exception as e:
            logger.debug(f"Live mic-bleed timeline update failed: {e}")

    def _line_up(self, source: _SourceBuffer) -> int:
        """Silent samples to put before ``source``'s first block, so that
        both streams count from the moment the first of them started. 0
        after the first block. System audio can start minutes after the
        mic: Windows sends none until something plays."""
        if source.lined_up:
            return 0
        now = time.monotonic()
        with self._clock_lock:
            source.lined_up = True
            if self._clock_t0 is None:
                self._clock_t0 = now
            late_s = now - self._clock_t0
        return int(late_s * self._sr) if late_s >= MIN_START_OFFSET_S else 0

    def subscribe(self, max_pending: int = 256) -> queue.Queue:
        """Return a Queue that will receive published segment dicts.

        A None value on the queue means the recording stopped — drain
        and close. SSE handler should call unsubscribe(q) on disconnect.
        """
        q: queue.Queue = queue.Queue(maxsize=max_pending)
        with self._consumers_lock:
            self._consumers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._consumers_lock:
            try:
                self._consumers.remove(q)
            except ValueError:
                pass

    def all_segments(self) -> List[dict]:
        """Snapshot of every segment published during the current
        recording (subject to the HISTORY_MAX_SEGMENTS cap).
        Used by the live-transcript rehydrate endpoint so the UI panel
        can repopulate after the user navigates away from the Record
        tab and back — without this, the panel resets to empty and
        new SSE events start fresh from whatever's next."""
        with self._history_lock:
            return list(self._history)

    def recent_segments(self, last_seconds: float = 600.0) -> List[dict]:
        """Snapshot of published segments whose `end` falls within the
        last `last_seconds` of the recording's timeline. The co-pilot
        tick endpoint calls this every ~45s to feed the LLM a rolling
        window — independent of the SSE fan-out (which is fire-and-forget
        and may have dropped chunks on slow consumers)."""
        with self._history_lock:
            snapshot = list(self._history)
        if not snapshot:
            return []
        # The latest end, not the last entry's: the two streams are
        # transcribed in turn, so the list is not in time order.
        cutoff = max(s.get("end", 0.0) for s in snapshot) - last_seconds
        return [s for s in snapshot if s.get("end", 0.0) >= cutoff]

    # ── Worker internals ─────────────────────────────────────────────

    def _fan_out(self, item: dict) -> None:
        with self._consumers_lock:
            consumers = list(self._consumers)
        for q in consumers:
            try:
                q.put_nowait(item)
            except queue.Full:
                logger.debug("Live event dropped — consumer too slow")

    def _retract(self, ids: List[int]) -> None:
        """Withdraw published segments: gone from history (so a
        reconnecting client's hydrate and the co-pilot never see them)
        and from every open view."""
        if not ids:
            return
        drop = set(ids)
        with self._history_lock:
            kept = [s for s in self._history if s.get("id") not in drop]
            self._history.clear()
            self._history.extend(kept)
        self._fan_out({"type": "retract", "ids": sorted(drop)})

    def _relabel(self, old: str, new: str) -> None:
        """Every segment shown under speaker_label ``old`` belongs under
        ``new`` — the tracker found them to be one person."""
        with self._history_lock:
            for s in self._history:
                if s.get("speaker_label") == old:
                    s["speaker_label"] = new
        self._fan_out({"type": "relabel", "from": old, "to": new})

    def _publish(self, segment: dict) -> None:
        """Record into the rolling history, then fan out to every
        consumer. History is the source of truth for the co-pilot tick;
        fan-out is best-effort — a slow SSE client gets its new segments
        dropped (queue.Full) rather than backpressuring the worker."""
        with self._history_lock:
            self._history.append(segment)
        with self._consumers_lock:
            consumers = list(self._consumers)
        for q in consumers:
            try:
                q.put_nowait(segment)
            except queue.Full:
                logger.debug("Live segment dropped — consumer too slow")

    def _transcribe_window(
        self, source: _SourceBuffer, audio: np.ndarray, window_start: float,
        *,
        loopback_source: Optional[_SourceBuffer] = None,
        tracker: Optional[object] = None,
    ) -> int:
        """Run faster-whisper on one window/chunk of audio from one
        source. Returns the count of non-empty segments published.

        For the loopback source, when a speaker tracker is wired in, we
        also assign ONE speaker_label for the whole chunk (see the
        module docstring's "live speaker labels" caveat for why it's
        per-chunk, not per Whisper sub-segment) — computed AFTER
        transcribe() returns, inline on this same worker thread. See
        the module docstring's "Why live speaker splitting happens on
        the same worker" section for why this doesn't need its own
        thread/queue.
        """
        if source is self._mic and source.label == SPEAKER_YOU and len(audio):
            try:
                verdict = self._bleed.mic_chunk(
                    window_start, window_start + len(audio) / source.sr)
            except Exception as e:
                logger.debug(f"Live mic-bleed check failed: {e}")
                verdict = None
            if verdict is not None:
                if verdict.hears_call and not self._bleed_announced:
                    self._bleed_announced = True
                    logger.info(
                        "Live: the mic is hearing the call (most mic speech "
                        "lands on far-end playback) — mic chunks on top of "
                        "playback are left to the system-audio stream")
                if verdict.drop:
                    logger.info(
                        f"Live [{source.label}] chunk @ {window_start:.1f}s "
                        f"dropped: {verdict.overlap:.0%} on far-end playback")
                    return 0
        engine = self._engine_provider()
        if engine is None:
            # Engine not loaded yet — drop the window. Better to show
            # silence than a sudden wall of buffered audio appearing
            # later. The /process pass produces the canonical transcript.
            logger.debug(
                f"Live window dropped [{source.label}] — engine not ready")
            return 0
        pending: List[dict] = []
        try:
            # Decode options come from core.decode_options, the same
            # place the batch pass gets them (core/transcription.py).
            # Two hand-built argument lists is how this path ended up
            # hardcoded to English AND without the glossary bias, so the
            # live transcript mis-heard the exact product and customer
            # terms the glossary exists to fix — while the transcript
            # written to disk got them right. `live=True` keeps the
            # cheaper beam and skips word timestamps; nothing else
            # differs between the two.
            segments_iter, _ = engine._model.transcribe(
                audio,
                **decode_options.build(
                    language=self._language,
                    initial_prompt=self._initial_prompt,
                    live=True,
                ),
            )
            # Inside the try: transcribe() only prepares the audio. The
            # model runs as this is iterated, so this is where running
            # out of GPU memory, for one, is raised.
            for s in segments_iter:
                text = (s.text or "").strip()
                if not text:
                    continue
                segment = {
                    "id": self._next_id,
                    "start": float(s.start) + window_start,
                    "end": float(s.end) + window_start,
                    "text": text,
                    "speaker": source.label,
                }
                self._next_id += 1
                pending.append(segment)
        except Exception as e:
            # This chunk only. Whatever was decoded before it is shown.
            logger.exception(
                f"Live transcribe call raised [{source.label}]: {e}")
        if not pending:
            return 0

        # The same speech heard by BOTH streams — far end through the
        # speakers into the mic, or the user's voice routed into system
        # audio — would otherwise show as two people saying the same
        # thing at once. See core/live_dedup for which copy is kept.
        try:
            decision = self._deduper.observe(
                source.label, [seg["id"] for seg in pending],
                " ".join(seg["text"] for seg in pending),
                _level_dbfs(audio))
        except Exception as e:
            logger.debug(f"Live cross-stream dedup failed: {e}")
            decision = None
        if decision is not None and decision.drop:
            logger.info(
                f"Live [{source.label}] chunk dropped as a duplicate of the "
                f"other stream ({len(pending)} segment(s))")
            return 0
        if decision is not None and decision.retract:
            logger.info(
                f"Live [{source.label}] chunk replaces {len(decision.retract)} "
                f"quieter duplicate segment(s) from the other stream")
            self._retract(decision.retract)
        # Speaker labelling runs only now, on a chunk that produced words
        # AND survived the cross-stream dedup. It used to run before
        # either: a chunk with no speech (music, a notification, room
        # noise) and a chunk later dropped as a duplicate of the other
        # stream (the user's own voice routed into system audio) still
        # trained or created live speakers, which is one way a two-person
        # call grew extra "Speaker N"s.
        speaker_label = self._label_speaker(
            source, audio, pending, window_start,
            loopback_source=loopback_source, tracker=tracker)
        for segment in pending:
            if speaker_label:
                segment["speaker_label"] = speaker_label
            self._publish(segment)
        return len(pending)

    def _label_speaker(self, source: "_SourceBuffer", audio: np.ndarray,
                       pending: List[dict],
                       window_start: float,
                       *,
                       loopback_source: Optional["_SourceBuffer"] = None,
                       tracker: Optional[object] = None) -> Optional[str]:
        """One live speaker label for a transcribed loopback chunk, or
        None. Fingerprints only the span Whisper heard speech in: the
        VAD chunk carries pre-roll and trailing silence that say nothing
        about the voice and dilute a short clip's embedding."""
        lb = loopback_source if loopback_source is not None else self._loopback
        trk = tracker if tracker is not None else self._speaker_tracker
        # If a newer recording has already started and replaced
        # self._loopback, this worker is a tail flush from the previous
        # recording: skip assign() so it cannot pollute the reset tracker.
        if (source is not lb or self._loopback is not lb or trk is None
                or len(audio) == 0 or not pending):
            return None
        sr = source.sr
        lo = int(max(0.0, min(s["start"] for s in pending) - window_start) * sr)
        hi = int((max(s["end"] for s in pending) - window_start) * sr)
        lo = max(0, min(lo, len(audio)))
        hi = max(lo, min(hi, len(audio)))
        speech = audio[lo:hi] if hi > lo else audio
        try:
            label = trk.assign(speech, sr)
            drain = getattr(trk, "drain_relabels", None)
            for old, new in (drain() if drain else []):
                self._relabel(old, new)
            return label
        except Exception as e:
            # Never let a speaker-ID failure take down the live
            # transcript — degrade to the plain "them" label for this
            # chunk only, exactly as if no tracker were wired.
            logger.debug(f"Live speaker assignment failed: {e}")
            return None

    def _try_drain_one(
        self,
        source: _SourceBuffer,
        *,
        loopback_source: Optional[_SourceBuffer] = None,
        tracker: Optional[object] = None,
    ) -> bool:
        """If `source` has a chunk ready (VAD boundary, or a full fixed
        window in fallback mode), transcribe and publish it. Returns
        True if work was done, False otherwise."""
        if source.vad_enabled:
            try:
                result = source.try_vad_chunk()
            except Exception as e:
                # VAD itself failed (should be rare — find_utterances
                # doesn't raise on well-formed numpy input, but a
                # corrupt buffer state is cheaper to degrade past than
                # to debug live). Downgrade this source to the fixed-
                # window fallback for the rest of the recording rather
                # than let a VAD bug silence the live preview entirely
                # (field report 2026-08-10: Zoom notetaker parity work
                # must never make the live transcript LESS reliable
                # than it was before).
                logger.warning(
                    f"Live VAD chunking failed [{source.label}]: {e} — "
                    f"falling back to the fixed {WINDOW_SECONDS:.0f}s "
                    f"window path for the rest of this recording")
                source.vad_enabled = False
                result = None
            if result is not None:
                start = source.next_window_start + result.start_offset_s
                source.next_window_start += result.consumed_s
                t0 = time.time()
                count = self._transcribe_window(
                    source, result.audio, start,
                    loopback_source=loopback_source, tracker=tracker)
                elapsed = time.time() - t0
                logger.info(
                    f"Live VAD chunk [{source.label}] @ {start:.1f}s "
                    f"({len(result.audio)/source.sr:.2f}s audio) → "
                    f"{count} segments in {elapsed:.1f}s")
                return True
            if source.vad_enabled:
                # Nothing ready yet (still waiting on trailing silence
                # or more audio) — not a failure, just not our turn.
                return False
            # Else: VAD just failed above and downgraded this source —
            # fall through to the fixed-window path below on this same
            # call so we don't wait an extra loop iteration.

        window = source.drain_window()
        if window is None:
            return False
        start = source.next_window_start
        source.next_window_start += len(window) / source.sr
        t0 = time.time()
        count = self._transcribe_window(
            source, window, start,
            loopback_source=loopback_source, tracker=tracker)
        elapsed = time.time() - t0
        logger.info(
            f"Live window [{source.label}] @ {start:.1f}s → {count} "
            f"segments in {elapsed:.1f}s")
        return True

    def _run(
        self,
        mic: Optional[_SourceBuffer] = None,
        loopback: Optional[_SourceBuffer] = None,
        tracker: Optional[object] = None,
    ) -> None:
        """Single worker loop. Drains whichever source has a full window
        ready (mic first, then loopback) so a hot mic doesn't starve the
        loopback or vice versa. On stop() this loop exits and we run a
        tail flush against both buffers."""
        mic = mic if mic is not None else self._mic
        loopback = loopback if loopback is not None else self._loopback
        def drain_one(source: _SourceBuffer) -> bool:
            """Nothing one chunk does may end the live transcript for the
            rest of the meeting: an exception that escaped this thread
            left it dead while the recording, and the buffers filling up
            behind it, went on."""
            try:
                return self._try_drain_one(
                    source, loopback_source=loopback, tracker=tracker)
            except Exception as e:
                logger.exception(
                    f"Live chunk failed [{source.label}], skipped: {e}")
                return False

        while self._running and self._loopback is loopback:
            # Mic first, then loopback — but if both have full windows
            # we'll come back around immediately and process the other on
            # the next iteration without sleeping.
            worked = drain_one(mic)
            worked = drain_one(loopback) or worked
            if not worked:
                # Half a second is short enough to feel responsive,
                # long enough to avoid a busy-wait spin.
                time.sleep(0.5)

        for source in (mic, loopback):
            try:
                self._flush_tail(source, loopback, tracker)
            except Exception as e:
                logger.exception(
                    f"Tail transcribe failed [{source.label}]: {e}")

    def _flush_tail(
        self, source: _SourceBuffer, loopback: _SourceBuffer,
        tracker: Optional[object],
    ) -> None:
        """Transcribe what ``source`` still holds after stop()."""
        while self._try_drain_one(
                source, loopback_source=loopback, tracker=tracker):
            pass
        while True:
            tail = source.drain_tail()
            if tail is None:
                return
            start = source.next_window_start
            source.next_window_start += len(tail) / source.sr
            if source.vad_enabled:
                # Same "never transcribe pure silence" rule as the
                # live chunking path — a tail that's entirely quiet
                # (e.g. the user stopped recording mid-pause) would
                # otherwise hand Whisper a silent clip and risk a
                # hallucinated line landing in the live preview's
                # last moment. Best-effort: if VAD itself raises on
                # this one-off tail clip, just transcribe it anyway
                # rather than lose the tail over a detector bug.
                try:
                    if not find_utterances(tail, source.sr):
                        logger.info(
                            f"Live tail [{source.label}] — pure "
                            f"silence, skipping "
                            f"({len(tail)/source.sr:.1f}s)")
                        continue
                except Exception as e:
                    logger.debug(
                        f"Tail VAD check failed [{source.label}], "
                        f"transcribing anyway: {e}")
            logger.info(
                f"Live tail [{source.label}] @ {start:.1f}s "
                f"({len(tail)/source.sr:.1f}s of audio)")
            self._transcribe_window(
                source, tail, start,
                loopback_source=loopback, tracker=tracker)


def _level_dbfs(audio: np.ndarray) -> float:
    """RMS level of one chunk, in dBFS (floor -120)."""
    if audio is None or len(audio) == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(audio.astype(np.float64)))))
    return 20.0 * float(np.log10(max(rms, 1e-6)))


def serialize_segment_sse(segment: dict) -> str:
    """Format a segment dict as a Server-Sent Events `data:` line."""
    return f"data: {json.dumps(segment)}\n\n"
