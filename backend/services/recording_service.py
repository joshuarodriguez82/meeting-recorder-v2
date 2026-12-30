"""
Orchestrates the full recording lifecycle.
"""

import asyncio
import json
import logging
import os
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Callable, List, Optional

import numpy as np
import soundfile as sf

from config.settings import Settings
from core import media_import
from core.audio_capture import AudioCapture
from core.diarization import DiarizationEngine
from core.live_transcriber import LiveTranscriber, TARGET_SR as LIVE_SR
from core.transcription import TranscriptionEngine
from models.segment import Segment
from models.session import Session
from services.speaker_profile_service import SpeakerProfileService
from utils import events, session_activity
from utils.atomic_io import replace_with_retry
from utils.audio_utils import merged_wav_problem
from utils.finalize_gate import finalize_slot
from utils.finalize_runner import run_finalize_subprocess
from utils.logger import get_logger
from utils.session_ids import checked_session_id


def _local_capture_dir() -> Path:
    """Local-only scratch directory for the WAV streams that the capture
    thread writes to during an active recording.

    ``recordings_dir`` is often pointed at OneDrive / iCloud / Dropbox
    for cross-device sync, but writing the live capture through a cloud
    filter driver causes contention severe enough to drop audio
    wholesale on long meetings. Use the OS temp dir (``%TEMP%`` on
    Windows, ``/tmp`` family elsewhere) — guaranteed local, fast, and
    cleaned up by the OS even if we miss a deletion on crash.
    """
    d = Path(tempfile.gettempdir()) / "meeting_recorder_capture"
    d.mkdir(parents=True, exist_ok=True)
    return d

logger = get_logger(__name__)

SESSION_LOG_FMT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

# Windows file attributes signalling a cloud-on-demand placeholder whose
# bytes aren't local yet (OneDrive Files-On-Demand, etc.).
_FILE_ATTRIBUTE_OFFLINE = 0x1000
_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
_FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000


def _ensure_audio_available(path: str) -> None:
    """Guarantee the WAV is readable from local disk before the
    transcribe/diarize pipeline opens it.

    Recordings dirs that live in OneDrive (the common case) get older
    files evicted to cloud-only placeholders: the file reports its full
    size but the content isn't on disk. pyannote's soundfile reader then
    raises an opaque 'invalid audio file' error mid-pipeline. Reading the
    bytes through once forces the cloud provider to hydrate the file
    locally.

    Raises RuntimeError with a clear, user-facing message when the file
    is missing, empty, or unreadable — far better than the raw pyannote
    docstring the user would otherwise see.
    """
    p = Path(path)
    if not p.exists():
        raise RuntimeError(
            "The audio file for this recording is missing — it may have "
            "been moved, deleted, or not yet synced down from the cloud.")
    try:
        st = p.stat()
    except OSError as e:
        raise RuntimeError(
            f"The audio file couldn't be accessed: {e}") from e
    if st.st_size < 1024:
        raise RuntimeError(
            "The audio file is empty or truncated — this recording didn't "
            "capture usable audio and can't be processed.")

    # Only pay the full-read cost when the file looks like a cloud
    # placeholder; a normal local file skips straight through.
    attrs = getattr(st, "st_file_attributes", 0) or 0
    is_placeholder = bool(attrs & (
        _FILE_ATTRIBUTE_OFFLINE
        | _FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
        | _FILE_ATTRIBUTE_RECALL_ON_OPEN
    ))
    if not is_placeholder:
        return

    logger.info(
        f"Audio file is a cloud placeholder ({p.name}); hydrating "
        f"{st.st_size/1024/1024:.1f} MB to local disk before processing.")
    try:
        with open(p, "rb") as f:
            while True:
                chunk = f.read(8 * 1024 * 1024)
                if not chunk:
                    break
    except OSError as e:
        raise RuntimeError(
            "The audio file couldn't be loaded — it may still be syncing "
            "from OneDrive. Wait a moment and process the session again."
        ) from e
    logger.info(f"Audio file hydrated: {p.name}")


# The local-copy + purge helpers (formerly defined here) moved to
# ``utils.audio_utils`` so they can be tested in isolation without
# pulling in ``config.settings`` (which has a 3.11/3.12 f-string
# compatibility bump pending). Re-exported under the old private names
# so any existing reference inside this module keeps working.
from utils.audio_utils import (
    copy_audio_to_local_for_processing as _copy_audio_to_local_for_processing,
    purge_processing_temp as _purge_processing_temp,
    _processing_temp_dir,
)

TARGET_SR = 16000

# A saved voice's name goes on a live speaker only when it beats the
# runner-up saved voice by this much (SpeakerProfileService.find_match's
# margin). Two similar saved voices both clearing the naming bar is how
# one person was shown under another's name. 0.08 is a starting point
# with no field data behind it yet: the per-recording live_speakers
# event and the INFO lines it logs are what will tune it.
LIVE_NAME_MARGIN = 0.08

# Mic duck gate (live transcription only). When far-end audio (loopback)
# is louder than DUCK_LEVEL_THRESHOLD, the user's mic is almost
# certainly picking up speaker bleed — at typical desktop speaker
# distances, anything the OS is rendering at moderate volume couples
# back into a webcam/desk mic. Multiply the mic chunk going into the
# LiveTranscriber by DUCK_ATTENUATION so the live "You" transcript
# doesn't get polluted with mangled echoes of what the loopback channel
# already transcribes cleanly. The smoothing keeps brief silences mid-
# sentence (a speaker's natural breathing pauses) from reopening the
# gate prematurely. Tuned conservatively — too-aggressive ducking would
# clip your own voice when you talk over someone.
#
# Disk-write path is NOT ducked. The full-fidelity mic WAV is preserved
# for the canonical post-stop transcript, where Whisper's VAD + the
# stereo merge handle echo more carefully than this naive gate ever
# could.
DUCK_LEVEL_THRESHOLD = 0.02   # ~ -34 dBFS RMS — quiet speech band
DUCK_ATTENUATION = 0.15
DUCK_SMOOTHING = 0.4          # EMA blend of new-chunk RMS into running
DUCK_STALE_S = 0.5            # no loopback for this long = nothing playing

# Dead-air watchdog silence floor. A chunk whose RMS clears this counts
# as "someone is talking" and resets the silence timer. ~ -50 dBFS in
# float space. Both the mic AND the loopback (far-end participants)
# feed this — if the user mutes their own mic but the other side keeps
# talking, the room is NOT dead and the watchdog must not auto-stop.
SILENCE_RMS_FLOOR = 0.003

# ── Live capture-confidence meters (mic_level / system_level) ──────────
#
# RMS → 0..1 mapping for the frontend meter bars. Raw linear RMS reads
# terribly on a meter: normal conversational speech (roughly -30 to
# -20 dBFS in this app's float32 capture) would sit at 3-10% width and
# look broken/dead even when capture is perfectly healthy, because
# human hearing (and speech level) is logarithmic. We convert to a
# dB-ish scale and clamp to a fixed window, so:
#
#   LEVEL_FLOOR_DB (-60 dBFS) → 0.0   (at/below the noise floor)
#   LEVEL_CEIL_DB  (-12 dBFS) → 1.0   (loud / approaching clipping)
#
# Anchor points against the constants already used elsewhere in this
# file, so the meter's "this counts as real audio" reading lines up
# with what the watchdog considers real audio:
#   SILENCE_RMS_FLOOR  (-50 dBFS, "someone is talking" floor) → ~0.17
#   DUCK_LEVEL_THRESHOLD (-34 dBFS, "quiet speech band")      → ~0.54
# i.e. quiet-but-real speech lands right around the middle of the
# meter, not pinned near zero — the failure mode this feature exists
# to prevent is a meter so compressed toward zero that "flowing" and
# "dead" look identical at a glance.
LEVEL_FLOOR_DB = -60.0
LEVEL_CEIL_DB = -12.0

def _rms_to_level(rms: float) -> float:
    """Map a linear-amplitude RMS value to a 0.0-1.0 meter width using
    the dB window documented above. Never raises — feeds directly into
    a UI meter, so a bad input degrades to 0.0 rather than crashing the
    status endpoint."""
    try:
        if rms <= 0.0 or not np.isfinite(rms):
            return 0.0
        db = 20.0 * np.log10(max(rms, 1e-9))
        level = (db - LEVEL_FLOOR_DB) / (LEVEL_CEIL_DB - LEVEL_FLOOR_DB)
        return float(min(1.0, max(0.0, level)))
    except Exception:
        return 0.0


# Stream-state thresholds (per mic / system-audio stream independently).
#
#   flowing — chunks are arriving AND a recent one cleared the "real
#             audio" floor (SILENCE_RMS_FLOOR for mic, DUCK_LEVEL_
#             THRESHOLD for system — the same floors the existing
#             dead-air watchdog already uses for each stream).
#   silent  — chunks are arriving but nothing has cleared that floor
#             recently. NORMAL: a muted mic, or a meeting where only
#             the far end is talking. Must never produce a warning.
#   dead    — no chunks have arrived at all recently. This is the
#             failure mode this feature exists to catch: the recording
#             is "running" but the capture path silently broke.
#
# STREAM_DEAD_S is intentionally short (chunks land at ~10 Hz per the
# capture-stall detector above) so the meter itself flips to "dead"
# quickly — the meter's job is fast, honest feedback. CAPTURE_WARNING_
# DEAD_S is deliberately longer: it gates the actionable banner text,
# so a single dropped chunk or a brief device hiccup doesn't cry wolf
# and train the user to ignore the banner when it matters. 45s mirrors
# "the next morning" horror story this feature exists to prevent, while
# still surfacing well within the meeting instead of after it.
STREAM_DEAD_S = 3.0
STREAM_FLOWING_RECENCY_S = 2.0
CAPTURE_WARNING_DEAD_S = 45.0
CAPTURE_WARNING_GRACE_S = 5.0  # spin-up grace, mirrors capture_stalled above


def _stream_state(
    last_chunk_at: Optional[datetime],
    last_audio_at: Optional[datetime],
    now: datetime,
) -> str:
    """Classify one stream (mic or system) as flowing/silent/dead from
    its two tracked timestamps. Pure function — no I/O, easy to unit
    test with injected timestamps instead of real sleeps."""
    if last_chunk_at is None:
        return "dead"
    if (now - last_chunk_at).total_seconds() >= STREAM_DEAD_S:
        return "dead"
    if (last_audio_at is not None
            and (now - last_audio_at).total_seconds() <= STREAM_FLOWING_RECENCY_S):
        return "flowing"
    return "silent"


class _LiveResampler:
    """One stream's blocks, converted for the live transcriber without
    its clock running fast.

    A block converted on its own is rounded UP to whole samples: 1024
    samples at 48 kHz become 342, not 341.33. That is 7 seconds an hour,
    and only while the stream is delivering, so the system-audio clock
    (silent much of a call) and the mic's drifted apart. This keeps count
    and gives back exactly what the audio so far amounts to."""

    def __init__(self) -> None:
        self._in = 0
        self._out = 0

    def _due(self, samples: int, src_sr: int, dst_sr: int) -> int:
        self._in += samples
        due = self._in * dst_sr // src_sr - self._out
        self._out += due
        return due

    def convert(self, audio: np.ndarray, src_sr: int,
                dst_sr: int) -> np.ndarray:
        due = self._due(len(audio), src_sr, dst_sr)
        return _resample_for_live(audio, src_sr, dst_sr)[:due]

    def skip(self, samples: int, src_sr: int, dst_sr: int) -> int:
        """Output samples that ``samples`` of undelivered silence come to."""
        return self._due(samples, src_sr, dst_sr)


def _resample_for_live(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Resample a mono float32 chunk for the live transcriber.

    Most mics report 48 kHz natively; faster-whisper expects 16 kHz.
    Per-chunk resample produces tiny artifacts at chunk boundaries, but
    the artifacts are imperceptible at speech-recognition fidelity and
    we'd lose more from a lock-coupled queue than we gain from a longer
    resample window. The canonical /process pass at stop-time uses
    full-window resample for the persisted transcript.
    """
    if src_sr == dst_sr:
        return audio.astype(np.float32, copy=False)
    # scipy.signal.resample_poly is the same routine utils/audio_utils
    # uses for the final merge — keep them consistent so live + final
    # transcripts have identical timing math.
    from math import gcd
    from scipy.signal import resample_poly
    g = gcd(src_sr, dst_sr)
    up = dst_sr // g
    down = src_sr // g
    out = resample_poly(audio.astype(np.float64, copy=False), up, down)
    return out.astype(np.float32)


@dataclass(frozen=True)
class _RecordingHandles:
    """Everything that belongs to ONE recording, copied off the service
    at the top of ``stop_recording``.

    WHY THIS EXISTS (field log 2026-09-15). Each recording's temp files,
    WAV writer, capture and session log live in fields on the single
    ``RecordingService``. ``stop_recording`` clears ``_recording`` early
    — deliberately, so the next back-to-back meeting can start without
    waiting out an 80-second finalize — and then waits in
    ``finalize_slot`` behind the previous meeting's finalize. During
    that wait the NEXT meeting's start rewrites those fields and the
    PREVIOUS meeting's stop, finishing, deletes and nulls them. Three
    back-to-back meetings on one machine produced:

      * meeting B finalized with mic path ``None`` — crash, audio lost;
      * meeting C's mic path nulled by A's cleanup, so C's stop found
        nothing to finalize and reported success in 0.1 s — 29 minutes
        lost with no error;
      * C's session log closed and copied out 28 minutes early by A.

    And with slightly different timing, B would have been saved with
    C's microphone audio — silently.

    The 2026-06-15 data-loss fix already applied this rule to
    ``_session`` alone. This extends it to every per-recording field:
    copy once, use only the copy, and clear a shared field only if it
    still holds THIS recording's value (see ``_clear_if_still_ours``).
    Step one of moving per-recording state off the singleton entirely.
    """

    capture: Any
    live_transcriber: Any
    speaker_stats: Optional[dict]
    wav_writer: Any
    mic_path: Optional[str]
    loopback_path: Optional[str]
    chunk_count: int
    conference_room_mode: bool
    missing_output: str
    log_handler: Any
    log_temp: Optional[str]
    log_final: Optional[str]


def _utc_offset() -> timedelta:
    """Local time minus UTC, now."""
    return datetime.now() - datetime.now(timezone.utc).replace(tzinfo=None)


def _missing_output_error(name: str) -> Optional[str]:
    """In the words core/capture_health classifies device errors by."""
    return f"Device unavailable: {name} is not connected" if name else None


class RecordingInProgressError(RuntimeError):
    """A recording was asked to start while one is running."""


@dataclass(frozen=True)
class _StoppedRecording:
    """What the teardown hands to the finalize: this recording's own
    fields, its capture closed and its microphone file complete."""

    session: Optional[Session]
    own: _RecordingHandles
    loopback_start_offset_s: Optional[float]
    capture_stats: Optional[dict]


class RecordingService:

    def __init__(
        self,
        settings: Settings,
        transcription_engine: Optional[TranscriptionEngine] = None,
        diarization_engine: Optional[DiarizationEngine] = None,
        profile_service: Optional[SpeakerProfileService] = None,
        on_status: Optional[Callable[[str], None]] = None,
    ):
        self._settings = settings
        self._transcription = transcription_engine
        self._diarization = diarization_engine
        # SpeakerProfileService is optional — when None we keep the v1
        # behaviour (no fingerprinting; speakers are session-local
        # SPEAKER_XX labels until manually renamed). Server.py wires it
        # up by default.
        self._profile_service = profile_service
        # Domain glossary used to bias transcription (Whisper
        # initial_prompt) and to correct known mis-hears afterward.
        # Optional + settable so server.py can wire it without changing
        # the constructor signature; None → transcription behaves exactly
        # as before.
        self.terminology = None
        self._on_status = on_status or (lambda _: None)
        self._session: Optional[Session] = None
        self._capture: Optional[AudioCapture] = None
        self._wav_writer: Optional[sf.SoundFile] = None
        self._wav_temp_path: Optional[str] = None
        self._chunks_lock = threading.Lock()
        self._recording = False
        # See unsaved_session().
        self._unsaved: dict[str, Session] = {}
        # Held by start_recording() from its "already recording?" check to
        # the streams being open, and by stop_recording() from the same
        # check to the streams and files being closed. NOT held during
        # the finalize that follows, which takes minutes: the next meeting
        # must be able to start as soon as the devices are free.
        self._lifecycle_lock = threading.Lock()
        self._capture_sr = TARGET_SR
        self._chunk_count = 0
        # Whether THIS recording was started in conference-room mode
        # (mic captures the whole room, system audio deliberately
        # skipped). Latched at start_recording and read at finalize:
        # channel-dominance attribution is meaningless in that mode —
        # "the mic" is not "the user" — so finalize records it as an
        # explicit stand-down reason in the sidecar instead of writing
        # a timeline nobody should act on. See
        # core/channel_attribution.evaluate_trust.
        self._conference_room_mode = False
        # Name of an output device the user records from that was not
        # there at the start. The recording is then microphone-only by
        # accident, which "no output configured" alone cannot say.
        self._missing_output = ""
        self._session_log_handler: Optional[logging.FileHandler] = None
        # Live transcription (#1 from the roadmap). Constructed lazily
        # on first start_recording so we don't pay the import cost at
        # backend startup. The provider closure lets the LiveTranscriber
        # see the current TranscriptionEngine even if it loads after
        # recording starts (fresh installs, no models warmed yet).
        self._live_transcriber: Optional[LiveTranscriber] = None
        # Display names from the current meeting's invite, set once the
        # session has its attendees (set_live_roster). None: no invite.
        self._live_roster: Optional[List[str]] = None
        # Rolling RMS of the most recent system-audio chunks. Used by
        # the mic duck gate (see _on_audio_chunk) — when far-end audio
        # is loud (other meeting participants talking), the user's mic
        # is also picking up bleed from their speakers, which shows up
        # as garbled "you said" segments mixed in with the real
        # transcript. We attenuate the mic copy that goes into live
        # transcription whenever loopback is hot. The mic WAV on disk
        # is untouched — full fidelity preserved for the canonical
        # post-stop transcript / processing.
        self._loopback_level_ema: float = 0.0
        self._live_mic_resampler = _LiveResampler()
        self._live_loopback_resampler = _LiveResampler()
        # Mirrors _loopback_level_ema above but for the mic stream — same
        # EMA smoothing approach (DUCK_SMOOTHING blend), fed from the RMS
        # _on_audio_chunk already computes for the silence-floor check
        # (no new RMS math on the audio path). Surfaced on /recording/
        # status as mic_level so the frontend can render a live meter —
        # see the "capture confidence" feature this whole block supports.
        self._mic_level_ema: float = 0.0
        # Auto-stop watchdog state. The audio callback updates
        # _last_speech_at whenever a chunk's RMS clears the silence
        # threshold; the watchdog periodically reads that timestamp to
        # decide whether the room has gone quiet. _meeting_scheduled_end
        # is the calendar-derived end time when start_recording was
        # called from a calendar tile; None for ad-hoc recordings.
        # _watchdog_warnings is the live set of warning dicts surfaced
        # via /recording/status to the frontend.
        self._last_speech_at: Optional[datetime] = None
        self._meeting_scheduled_end: Optional[datetime] = None
        self._watchdog_warnings: List[dict] = []
        self._watchdog_lock = threading.Lock()
        # Rate-limit the per-tick watchdog diagnostic log so it doesn't
        # drown out the rest of backend.log (status polls fire at 1 Hz).
        self._watchdog_last_log_at: Optional[datetime] = None
        # Wall-clock time of the most recent audio chunk write. Used by
        # the capture-stall detector in watchdog_tick — if no chunks
        # arrive for >30s during an active recording, something has
        # silently broken the capture path (device unplugged, OS audio
        # session killed, OneDrive locking the file). The user should
        # know IMMEDIATELY rather than discovering 30 min of silence
        # after the meeting.
        self._last_chunk_at: Optional[datetime] = None
        # Per-stream capture-confidence bookkeeping (mic side reuses
        # _last_chunk_at above as "last chunk received at all"; loopback
        # gets its own since it wasn't previously tracked independently).
        # The "_audio_at" timestamps below are narrower than "_chunk_at":
        # only chunks that clear that stream's real-audio floor bump
        # them, so flowing vs. silent can be told apart from chunks vs.
        # no-chunks. See _stream_state() near the top of this module.
        self._last_mic_audio_at: Optional[datetime] = None
        self._last_loopback_chunk_at: Optional[datetime] = None
        self._last_loopback_audio_at: Optional[datetime] = None

    @property
    def current_session(self) -> Optional[Session]:
        return self._session

    @property
    def is_recording(self) -> bool:
        return self._recording

    @property
    def live_transcriber(self) -> Optional[LiveTranscriber]:
        """Exposed so the SSE endpoint in server.py can subscribe to
        the active recording's segment stream."""
        return self._live_transcriber

    def set_live_roster(self, attendees: Optional[List[str]],
                        organizer: str = "") -> None:
        """Hand the meeting's invite to the live speaker tracker. Called
        once the session has its attendees, which the start route sets
        AFTER start_recording returns.

        Two effects, both only when the invite lists attendees (the
        extension calendar source gives only an organiser, and one
        known name is not a head-count):
          * the live speaker cap becomes the invite's head-count. That
            is the far end plus one spare seat for someone not invited,
            since the user is on the invite but not on the far-end
            stream;
          * saved voices may lend their names only to people on it."""
        from core.live_speakers import MAX_ROSTER_SPEAKERS
        from core.speaker_roster import head_count, roster_names

        count = head_count(attendees, organizer)
        if count <= 0:
            self._live_roster = None
            return
        self._live_roster = roster_names(attendees, organizer)
        capped = min(count, MAX_ROSTER_SPEAKERS)
        live = self._live_transcriber
        tracker = live.speaker_tracker if live is not None else None
        setter = getattr(tracker, "set_max_speakers", None)
        if setter is not None:
            try:
                setter(capped)
            except Exception as e:
                logger.debug(f"Live speaker cap not applied: {e}")
        logger.info(
            f"Live speakers: invite lists {count} people (cap {capped})")

    def screenshot_dir(self) -> Optional[Path]:
        """Per-session screenshot folder, created on demand. None when
        no session is active. Lives under recordings_dir so screenshots
        are retained/cleaned up alongside the rest of the meeting's
        artifacts and can be reused later like any other file."""
        if self._session is None:
            return None
        d = (Path(self._settings.recordings_dir) / "screenshots"
             / f"session_{self._session.session_id}")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def add_screenshot(self, path: str) -> bool:
        """Attach a captured screenshot to the active session's
        in-memory list, which stays authoritative for the running
        recording. The full session (including this list) is written
        to the session JSON on stop/process as always; server.py's
        /recording/screenshot handler additionally mirrors it to disk
        right away, best-effort, so a mid-recording crash doesn't
        orphan a screenshot that was already taken. Returns False if
        there's no session, or it is not a file in this recording's own
        screenshot folder: the picture is sent to the AI provider."""
        folder = self.screenshot_dir()
        if folder is None or not path:
            return False
        shot = Path(path)
        if not shot.is_file() or shot.resolve().parent != folder.resolve():
            return False
        if path not in self._session.screenshots:
            self._session.screenshots.append(path)
        return True

    def set_session(self, session: Session) -> None:
        """Allow an externally created session (e.g. loaded file) to be processed."""
        self._session = session

    def use_settings(
        self, settings: Settings,
        profile_service: Optional[SpeakerProfileService],
    ) -> None:
        """Take over newly saved settings. The recorder itself stays: it
        may still be finishing the last meeting."""
        self._settings = settings
        self._profile_service = profile_service

    def set_engines(
        self,
        transcription_engine: TranscriptionEngine,
        diarization_engine: DiarizationEngine,
    ) -> None:
        """Attach AI engines after deferred model loading."""
        self._transcription = transcription_engine
        self._diarization = diarization_engine

    @property
    def can_process(self) -> bool:
        return self._transcription is not None and self._diarization is not None

    def _model_unavailable_reason(self) -> str:
        """Why the engines are missing, in words a user can act on.

        `model_status_provider` is injected by the app (server.py wires
        it to the loader's own flags). Absent — direct construction in a
        test, an older caller — this degrades to the generic sentence
        rather than raising, because a guard must never fail on its way
        to reporting a failure.
        """
        provider = getattr(self, "model_status_provider", None)
        if provider is None:
            return ("AI models are not loaded. Check API keys in "
                    "File > Settings.")
        try:
            from core.model_status import describe_unavailable
            return describe_unavailable(provider())
        except Exception as e:  # noqa: BLE001
            logger.debug(f"model status unavailable: {e}")
            return ("AI models are not loaded, and the reason could not "
                    "be determined.")

    def _build_live_speaker_tracker(self):
        """Best-effort construction of the live "them"-speaker splitter.

        Field report 2026-08-10 (Zoom notetaker parity): splits the
        loopback stream's single "them" bucket into distinct
        Speaker N labels (or a known SpeakerProfile's real name) inside
        the live preview, using the same ECAPA encoder the canonical
        post-stop pipeline already depends on
        (core/speaker_embeddings.py).

        Progressive enhancement, never a hard dependency: if
        speechbrain/torch aren't importable (is_available() False —
        same probe core/speaker_embeddings.py's own callers use), we
        return None and LiveTranscriber degrades to its pre-existing
        behavior — every loopback segment stays plain "them" with no
        speaker_label field. Any import/construction failure is
        swallowed the same way live transcription itself degrades
        (see the try/except around this call in start_recording).

        Kill switch: `live_speaker_split_enabled` (default True). When
        the user turns it off we return None here, which is the same
        code path as "speechbrain isn't installed" — every loopback
        segment keeps the plain "them" label and NO embedding work
        happens at all (LiveTranscriber only calls assign() when a
        tracker is wired in). Field report 2026-08-11: the live splitter
        over-split one voice into nine labels, so there has to be a way
        to switch the whole feature off without downgrading the app.
        """
        if not bool(getattr(
                self._settings, "live_speaker_split_enabled", True)):
            logger.info("Live speaker splitting disabled by user setting; "
                        "loopback segments stay labelled 'them'.")
            return None
        try:
            from core.speaker_embeddings import embed_utterance, is_available
            if not is_available():
                return None
            from core.live_speakers import (
                LiveSpeakerTracker, CENTROID_NAME_THRESHOLD)

            profile_service = self._profile_service

            def _profile_lookup(embedding):
                if profile_service is None:
                    return None
                # Ask the profile store with the LIVE naming bar, not
                # its own post-stop default (0.75). Field report
                # 2026-08-11: at 0.75 a female speaker was labelled
                # "JOHN DOE" mid-call. LiveSpeakerTracker re-checks
                # the returned similarity against the same constant —
                # belt and braces, because a wrong name is the worst
                # failure mode this feature has.
                # The LOWER of the two live naming bars: a single clip is
                # held to PROFILE_NAME_THRESHOLD by the tracker itself, a
                # speaker's averaged voice to CENTROID_NAME_THRESHOLD.
                # Only voices of people on the invite, when the invite
                # lists them, and only a clear winner among those: a
                # saved colleague who is not on this call can no longer
                # lend their name to someone who is.
                roster = list(self._live_roster or [])
                allow = None
                if roster:
                    from core.speaker_roster import roster_has_name

                    def allow(p, _r=roster):
                        return roster_has_name(p.display_name, _r)
                match = profile_service.find_match(
                    embedding, threshold=CENTROID_NAME_THRESHOLD,
                    margin=LIVE_NAME_MARGIN, allow=allow)
                if match is None:
                    return None
                profile, similarity = match
                return profile.display_name, similarity

            return LiveSpeakerTracker(
                embed_fn=embed_utterance,
                profile_lookup=_profile_lookup,
            )
        except Exception as e:
            logger.warning(f"Live speaker tracker unavailable: {e}")
            return None

    def unsaved_session(self, session_id: str) -> Optional[Session]:
        """The session in memory, for a recording that is running or being
        finished: it is written over its file once more at the end, so an
        edit to the file has to be made here as well. The next recording
        can be running by then."""
        return self._unsaved.get(session_id)

    def session_saved(self, session_id: str) -> None:
        """The finished recording is in its file."""
        self._unsaved.pop(session_id, None)

    def start_recording(
        self,
        mic_device_index: Optional[int],
        output_device_index: Optional[int],
        scheduled_end: Optional[datetime] = None,
        conference_room_mode: bool = False,
        missing_output: str = "",
        prepare: Optional[Callable[[Session], None]] = None,
    ) -> Session:
        """``prepare`` puts the name, client and invite on the new session
        before anything can see it. Opening the devices takes seconds, and
        whoever read the session meanwhile found it nameless."""
        # A second start (a double click, or a click racing the calendar
        # auto-record) waits here and is then refused; both used to pass
        # the check and open the devices twice. A start that arrives
        # while the last recording is still closing its streams waits for
        # them, instead of sharing its transcriber and its WAV writer.
        with self._lifecycle_lock:
            if self._recording:
                raise RecordingInProgressError(
                    "A recording is already in progress.")
            before = (self._session, self._session_log_handler)
            try:
                return self._start_locked(
                    mic_device_index, output_device_index,
                    scheduled_end, conference_room_mode, missing_output,
                    prepare)
            except Exception:
                # Nothing is recording: release what this start had
                # already claimed. A log handler left on the root logger
                # would collect every later line. Compared with what was
                # there before, because the last meeting's log is still
                # open while that meeting finalizes.
                self._recording = False
                if self._session_log_handler is not before[1]:
                    self._stop_session_log()
                if self._session is not None \
                        and self._session is not before[0]:
                    session_activity.mark_done(self._session.session_id)
                    self.session_saved(self._session.session_id)
                raise

    def _start_locked(
        self,
        mic_device_index: Optional[int],
        output_device_index: Optional[int],
        scheduled_end: Optional[datetime],
        conference_room_mode: bool,
        missing_output: str = "",
        prepare: Optional[Callable[[Session], None]] = None,
    ) -> Session:
        # Reset watchdog state at the start of every recording. We seed
        # last_speech_at to "now" so the silence timer doesn't fire
        # immediately on a freshly-started recording before any audio
        # has come through.
        self._utc_offset = _utc_offset()
        self._last_speech_at = self._now()
        self._stall_logged_at = None
        self._meeting_scheduled_end = scheduled_end
        # Reset the diagnostic-log rate limiter too so the FIRST tick of
        # this recording always emits a line — otherwise a stop+restart
        # within 60s suppresses the very log entry you'd need to debug
        # an early auto-stop on the new recording.
        self._watchdog_last_log_at = None
        with self._watchdog_lock:
            self._watchdog_warnings = []

        session_id = uuid.uuid4().hex[:8].upper()
        session = Session(session_id=session_id)
        if prepare is not None:
            prepare(session)
        self._session = session
        self._unsaved[session_id] = session
        session_activity.mark_busy(session_id)
        # Stamp the planned final audio path NOW so the JSON stub we
        # write next has a recovery target even if finalize never runs.
        # The file itself doesn't exist yet — it will after stop. See
        # _write_session_stub() for the survives-crash rationale.
        self._session.audio_path = self._build_audio_path(session_id)
        self._write_session_stub(self._session)

        # Start per-session log file
        self._start_session_log(session_id)

        self._recording = True
        self._conference_room_mode = bool(conference_room_mode)
        self._missing_output = str(missing_output or "")
        self._chunk_count = 0
        self._last_chunk_at = None
        self._loopback_level_ema = 0.0
        self._mic_level_ema = 0.0
        self._live_mic_resampler = _LiveResampler()
        self._live_loopback_resampler = _LiveResampler()
        self._last_mic_audio_at = None
        self._last_loopback_chunk_at = None
        self._last_loopback_audio_at = None
        recordings_dir = Path(self._settings.recordings_dir)
        recordings_dir.mkdir(parents=True, exist_ok=True)
        # Active-capture temp WAVs go to a LOCAL-only dir, never under
        # recordings_dir. When recordings_dir is on OneDrive / iCloud /
        # Dropbox, the cloud sync engine's filter driver fights the
        # capture thread for file-lock + write bandwidth: every audio
        # sample queues, the ring buffer overflows, samples are dropped
        # silently, and the result is exactly the field repro on the
        # Initech 2h25m call — "you got 28 min of audio in a 149-min
        # recording — about 121 min appears to be missing", with
        # mic↔loopback drift of multiple thousand seconds. The final
        # merged WAV still writes to recordings_dir on stop (one-shot
        # write, OneDrive can absorb that fine).
        capture_dir = _local_capture_dir()
        self._loopback_temp_path = str(
            capture_dir / f"_loopback_{session_id}.wav"
        ) if output_device_index is not None else None
        self._capture = AudioCapture(
            mic_device_index=mic_device_index,
            output_device_index=output_device_index,
            on_chunk=self._on_audio_chunk,
            loopback_wav_path=self._loopback_temp_path,
            # Tee loopback into the live transcriber so other meeting
            # participants' audio appears in the live preview alongside
            # the user's voice. None when output_device_index is None
            # (no system-audio capture configured).
            on_loopback_chunk=(self._on_loopback_chunk
                               if output_device_index is not None else None),
            on_loopback_gap=(self._on_loopback_gap
                             if output_device_index is not None else None),
        )

        try:
            self._capture.start()
            if hasattr(self._capture, 'actual_sr'):
                self._capture_sr = self._capture.actual_sr
            else:
                self._capture_sr = TARGET_SR
        except Exception as e:
            self._recording = False
            self._capture = None
            raise RuntimeError(f"Failed to start audio capture: {e}") from e

        # Open a temp WAV file to stream audio to disk during recording.
        # MUST be the local-only capture dir, NOT recordings_dir — see
        # the longer comment at the loopback-temp assignment above for
        # the OneDrive contention story.
        try:
            capture_dir = _local_capture_dir()
            self._wav_temp_path = str(
                capture_dir / f"_recording_{session_id}.wav"
            )
            self._wav_writer = sf.SoundFile(
                self._wav_temp_path,
                mode="w",
                samplerate=self._capture_sr,
                channels=1,
                subtype="FLOAT",
            )
        except Exception as e:
            self._recording = False
            self._capture.stop()
            self._capture = None
            raise RuntimeError(f"Failed to open recording file: {e}") from e

        # Recording without the other participants is a degraded start,
        # not a normal one. Counted once, here, with a reason code; the
        # live warning and the session's own warning come from
        # core/capture_health. Best-effort: telemetry must never be the
        # thing that stops a recording from starting.
        loopback_error = (
            getattr(self._capture, "loopback_error", None)
            if output_device_index is not None
            else _missing_output_error(self._missing_output))
        if loopback_error:
            try:
                from core.capture_health import classify_open_error
                events.emit(
                    events.CAPTURE_DEGRADED,
                    session_id=session_id,
                    stream="system",
                    reason=classify_open_error(loopback_error))
            except Exception:  # noqa: BLE001
                logger.debug("Could not record capture.degraded",
                             exc_info=True)

        # Spin up live transcription only if the user hasn't disabled it
        # in Settings. When disabled we skip the LiveTranscriber thread
        # AND the per-chunk resampling in _on_audio_chunk, saving CPU on
        # long calls. The canonical post-stop transcript runs regardless.
        live_enabled = bool(
            getattr(self._settings, "live_transcription_enabled", True))
        try:
            if not live_enabled:
                logger.info("Live transcription disabled by user setting; "
                            "skipping LiveTranscriber spawn.")
                self._live_transcriber = None
            else:
                # A fresh tracker for every recording, so the Settings
                # toggle takes effect on the next recording instead of
                # the next app start, and no roster or cap carries over.
                self._live_roster = None
                tracker = self._build_live_speaker_tracker()
                # A new transcriber for every recording. The last one's
                # worker can still be transcribing its final seconds
                # when this recording starts; sharing one object let
                # those lines into this meeting's transcript, history
                # and Co-Pilot.
                self._live_transcriber = LiveTranscriber(
                    engine_provider=lambda: self._transcription,
                    speaker_tracker=tracker,
                )
                # In conference room mode the mic is capturing multiple
                # in-room people, not "you" specifically — pass the room
                # label so live segments render with a neutral badge
                # rather than "You".
                # Language and glossary are read now, so a settings
                # change takes effect on the next Start.
                self._live_transcriber.start(
                    LIVE_SR, conference_room_mode=conference_room_mode,
                    vad_enabled=bool(
                        getattr(self._settings, "live_vad_enabled", True)),
                    language=getattr(
                        self._settings, "whisper_language", "en") or "en",
                    initial_prompt=self._live_initial_prompt(),
                )
        except Exception as e:
            # Live transcription failure is never fatal — recording must
            # still proceed even if streaming text doesn't.
            logger.warning(f"Live transcription unavailable: {e}")
            self._live_transcriber = None

        self._on_status(f"Recording started — Session {session_id}")
        logger.info(f"Session {session_id} recording started.")
        return self._session

    def stop_recording(
        self, expected_session_id: Optional[str] = None,
    ) -> Optional[Session]:
        """Stop the running recording and write its session WAV.

        Returns None when there was nothing to stop: no recording is
        running, or the one running is not ``expected_session_id``. Two
        stops can arrive for one recording (the Stop button, the watchdog
        timer and the status poll all call this), and by the time the
        second runs the next meeting may have started. The first stop
        returns the session; the others must neither end the new meeting
        nor report the old one again, because the caller starts
        processing whatever is returned.
        """
        with self._lifecycle_lock:
            stopped = self._teardown_locked(expected_session_id)
        if stopped is None:
            return None
        try:
            return self._finalize_stopped(stopped)
        finally:
            if stopped.session is not None:
                session_activity.mark_done(stopped.session.session_id)

    def _teardown_locked(
        self, expected_session_id: Optional[str],
    ) -> Optional[_StoppedRecording]:
        """Close the running recording's streams and files. The first
        half of stop_recording(), run under the lifecycle lock."""
        if not self._recording or not self._capture:
            return None
        running_id = self._session.session_id if self._session else None
        if expected_session_id and expected_session_id != running_id:
            logger.info(
                f"[stop] ignored: asked to stop session "
                f"{expected_session_id}, but {running_id} is recording")
            return None

        # Step-by-step instrumentation so a hung or crashed stop has a
        # clear timeline pointing at the offending step. Without these,
        # the log just trails off mid-stop and you can't tell whether
        # capture, the live transcriber, the WAV merge, or session save
        # was the one that hung. Each step logs entry + elapsed.
        _t = time
        logger.info("[stop] begin")

        # DATA-LOSS FIX (field repro 2026-06-15): snapshot `self._session`
        # into a LOCAL variable at the top of stop_recording. The prior
        # implementation read `self._session` ~25 times across the stop
        # path (audio_path assignment, ended_at, sync-integrity stamping,
        # final-path computation). If a concurrent processing path called
        # `set_session(other)` while stop_recording was running (the
        # exact race that fired on 2026-06-15 when VDL's auto-process
        # called set_session(VDL) mid-Hooli-recording), every later
        # `self._session` read would resolve to the WRONG session — and
        # `_build_audio_path(self._session.session_id)` then wrote
        # Hooli's audio to VDL's WAV path, while `self._session.ended_at
        # = ...` stamped VDL's JSON with Hooli's stop time. Both halves
        # of the visible bug came from this single shared-mutable-state
        # read. Capture `_session` exactly once here; the local survives
        # any concurrent reassignment.
        session = self._session
        # Same rule, every other per-recording field. Taken BEFORE
        # `_recording` goes False: from the next line on, a new meeting
        # may start and overwrite all of these. See _RecordingHandles.
        _trk = (
            self._live_transcriber.speaker_tracker
            if self._live_transcriber is not None else None
        )
        _stats_fn = getattr(_trk, "stats", None)
        _snap_stats = None
        if _stats_fn is not None:
            try:
                _snap_stats = dict(_stats_fn())
            except Exception as e:
                logger.debug(f"[stop] live speaker stats snapshot failed: {e}")
        own = _RecordingHandles(
            capture=self._capture,
            live_transcriber=self._live_transcriber,
            speaker_stats=_snap_stats,
            wav_writer=self._wav_writer,
            mic_path=self._wav_temp_path,
            loopback_path=getattr(self, "_loopback_temp_path", None),
            chunk_count=int(self._chunk_count or 0),
            conference_room_mode=bool(self._conference_room_mode),
            missing_output=str(getattr(self, "_missing_output", "") or ""),
            log_handler=self._session_log_handler,
            log_temp=getattr(self, "_session_log_temp", None),
            log_final=getattr(self, "_session_log_final", None),
        )

        self._recording = False
        # Grab the per-stream wallclock anchors before tearing the capture
        # down. If both arrived (mic always does; loopback only when system
        # audio is captured) the difference is the real cross-stream start
        # offset and gets passed to the merge step. None means: fall back to
        # the legacy right-aligned heuristic.
        mic_start = getattr(own.capture, "mic_start_monotonic", None)
        lb_start = getattr(own.capture, "loopback_start_monotonic", None)
        if mic_start is not None and lb_start is not None:
            loopback_start_offset_s = max(0.0, lb_start - mic_start)
        else:
            loopback_start_offset_s = None
        # Grab read-only capture telemetry before we tear the capture down,
        # for the sync-integrity report computed after finalize.
        try:
            capture_stats = (
                own.capture.get_capture_stats() if own.capture else None)
        except Exception as e:
            logger.warning(f"[stop] get_capture_stats failed: {e}")
            capture_stats = None
        logger.info("[stop] capture.stop() …")
        t = _t.monotonic()
        try:
            own.capture.stop()
        except Exception as e:
            logger.exception(f"[stop] capture.stop raised: {e}")
        logger.info(f"[stop] capture.stop done in {_t.monotonic()-t:.1f}s")
        self._clear_if_still_ours("_capture", own.capture)

        # TIMING FIX: stamp ended_at HERE — the moment capture actually
        # stops — not after finalize returns. Finalize (WAV merge,
        # optional AEC, resample) is a subprocess spawned further down
        # and can legitimately take minutes on a long meeting (278s
        # observed with AEC on); the old code stamped ended_at AFTER
        # that subprocess returned, so `expected_s` (ended_at -
        # started_at, used by both AUDIO_INTEGRITY and SYNC_INTEGRITY
        # below) silently included the entire finalize duration. Field
        # proof: two AEC-enabled stops showed mic_gap tracking finalize
        # duration to within 0.5s (278.5s finalize -> 278.9s gap; 144.8s
        # -> 145.2s) — no audio was lost, finalize time was just being
        # counted as capture time. Finalize's own cost is now recorded
        # separately in session.finalize_duration_s once it completes.
        if session:
            session.ended_at = datetime.now()

        # Stop the live transcriber FIRST (before joining the audio
        # threads) so its tail flush + None sentinel reach SSE clients
        # while they're still listening. The 10-second join inside
        # stop() covers the worst case where Whisper is mid-window.
        if own.live_transcriber is not None:
            logger.info("[stop] live_transcriber.stop() …")
            t = _t.monotonic()
            try:
                own.live_transcriber.stop()
            except Exception as e:
                logger.warning(f"[stop] live transcriber raised: {e}")
            # One line per recording on how the live speaker tracker
            # decided: the evidence a "too many speakers" report needs,
            # in counts only (events.jsonl carries no names). Uses the
            # dict snapshotted at the top of stop_recording so a
            # back-to-back start_recording() resetting the tracker
            # cannot zero out or mix this meeting's counts.
            if own.speaker_stats is not None and session is not None:
                try:
                    events.emit(events.LIVE_SPEAKERS, session.session_id,
                                **own.speaker_stats)
                except Exception as e:
                    logger.debug(f"[stop] live speaker stats not logged: {e}")
            logger.info(
                f"[stop] live_transcriber.stop done in {_t.monotonic()-t:.1f}s")

        # Close the streaming WAV file
        logger.info("[stop] close mic WAV writer …")
        t = _t.monotonic()
        with self._chunks_lock:
            if own.wav_writer is not None:
                try:
                    own.wav_writer.close()
                except Exception as e:
                    logger.exception(f"[stop] mic WAV close raised: {e}")
                if self._wav_writer is own.wav_writer:
                    self._wav_writer = None
        logger.info(f"[stop] close mic WAV done in {_t.monotonic()-t:.1f}s")
        return _StoppedRecording(
            session=session,
            own=own,
            loopback_start_offset_s=loopback_start_offset_s,
            capture_stats=capture_stats,
        )

    def _finalize_stopped(
        self, stopped: _StoppedRecording,
    ) -> Optional[Session]:
        """Merge a stopped recording's files into its session WAV and
        check the result. The second half of stop_recording(); runs
        without the lifecycle lock, so another meeting may be recording."""
        _t = time
        stop_t0 = _t.monotonic()
        session, own = stopped.session, stopped.own
        loopback_start_offset_s = stopped.loopback_start_offset_s
        capture_stats = stopped.capture_stats

        if session and own.chunk_count > 0 and own.mic_path:
            # Stream-merge mic + loopback into final WAV with bounded memory.
            # Earlier versions sf.read() both files fully into RAM before
            # mixing — a 36-minute 48kHz session allocates ~2-3 GB and can
            # trigger a native STATUS_ACCESS_VIOLATION on stop (lost session).
            loopback_path = own.loopback_path
            final_path = self._build_audio_path(session.session_id)
            # FINALIZE-IN-PROGRESS STATE (field repro 2026-08-14): stamp
            # this BEFORE the stub write (so it's on disk before the
            # subprocess is even spawned) and clear it the instant the
            # subprocess returns. Without this, a session mid-finalize
            # and a session whose audio genuinely vanished were
            # indistinguishable to every reader (including
            # /sessions/{id}/process) — see Session.finalize_status for
            # the full rationale.
            #
            # SERIALIZED FINALIZE (field data 2026-08, 192-278s observed
            # with echo cancellation on — ~40x the pre-AEC cost): a
            # second finalize (a back-to-back meeting's stop, a bulk
            # re-process/export, or the startup orphan-recovery sweep)
            # running at the same time as this one would compete for
            # cores with a still-live recording and drop frames. Route
            # through the single process-wide gate in utils.finalize_
            # gate — see that module's docstring for the full rationale
            # and the other call site (recovery_service.recover_orphans).
            # Stamp "finalizing" here first (this may briefly be wrong —
            # ``_mark_queued`` below corrects it to "queued" if another
            # finalize turns out to already hold the gate) so a backend
            # crash in the moment before we even ask for the gate still
            # leaves a real, non-None state on disk for recovery to see.
            session.finalize_status = "finalizing"
            session.finalize_started_at = datetime.now()
            session.finalize_error = None
            # Re-write the stub session JSON with started_at + planned
            # audio_path BEFORE finalize. If finalize segfaults the
            # process (the 8B88C1C3 case), the JSON is already on disk
            # and the session appears in the list with the temp WAVs
            # ready for recovery, instead of the meeting vanishing.
            # This also persists finalize_status="finalizing" to disk
            # BEFORE the blocking subprocess call below, so any reader
            # (e.g. a concurrent /sessions/{id}/process request) that
            # loads the session JSON while finalize is running sees the
            # real state instead of the stale pre-stop stub.
            echo_cancellation_requested = bool(
                getattr(self._settings, "echo_cancellation_enabled", False))
            # Recorded BEFORE the stub write so a reader that loads this
            # session mid-finalize can tell whether AEC is part of THIS
            # finalize. `aec_outcome` cannot answer that: it is only set
            # once finalize returns, so for the entire window the user
            # is actually looking at the progress banner it is None.
            #
            # Field report 2026-08-20: the Sessions list said
            # "Finalizing — echo cancellation can take several minutes"
            # on a session whose event log recorded
            # `aec_requested: False`. AEC was correctly OFF and
            # correctly not running; the banner named it anyway, because
            # the text was unconditional. Reporting work that is not
            # happening is the same class of defect as reporting a
            # result that was never established — it just points the
            # other way.
            session.finalize_aec_requested = echo_cancellation_requested
            self._write_session_stub(session)
            # Channel-dominance attribution, default ON (see
            # config/settings.py's channel_attribution_enabled). This is
            # the ONLY point in the app's lifetime where both raw
            # streams still exist — the `finally` block below deletes
            # them the moment the merge succeeds — so the who-is-who
            # evidence is captured here or never.
            channel_attribution_requested = bool(
                getattr(self._settings, "channel_attribution_enabled", True))

            # Whether this stop ever had to wait behind another
            # finalize. Recorded on the finalize.completed event because
            # "the app looked stuck for four minutes" and "finalize took
            # four minutes" are different bugs with the same symptom,
            # and the human log only tells them apart by the presence
            # of a separate "queued behind" line somewhere above.
            was_queued = {"v": False}

            def _mark_queued() -> None:
                # Invoked by finalize_slot() from this same thread,
                # exactly once, ONLY when another finalize already holds
                # the process-wide gate — before we block waiting for
                # it. Flips the eager "finalizing" guess above to the
                # true "queued" state and persists it immediately, so
                # /sessions/{id}/process and the UI tell the user this
                # stop is waiting behind another job instead of looking
                # silently stuck for however long that job takes.
                # Reuses finalize_status / finalize_started_at — no
                # parallel field.
                was_queued["v"] = True
                session.finalize_status = "queued"
                session.finalize_started_at = datetime.now()
                session.finalize_error = None
                self._write_session_stub(session)
                logger.info(
                    f"[stop] finalize for session {session.session_id} "
                    f"queued behind another in-flight finalize")

            t = _t.monotonic()
            # Set only when the merge itself returned. The cleanup at the
            # bottom deletes the raw capture on the strength of this.
            merge_succeeded = False
            try:
                with finalize_slot(on_queued=_mark_queued):
                    # We now hold the one process-wide finalize slot.
                    # Re-stamp "finalizing" (state may have been flipped
                    # to "queued" above) and restart the clock here, not
                    # when this stop first asked for the slot — a run
                    # that had to wait behind another job must not have
                    # that wait counted as its own finalize_duration_s.
                    session.finalize_status = "finalizing"
                    session.finalize_started_at = datetime.now()
                    session.finalize_error = None
                    self._write_session_stub(session)
                    logger.info(
                        f"[stop] finalize_recording_streaming → {final_path} …")
                    t = _t.monotonic()
                    # SUBPROCESS-ISOLATED FINALIZE (v2.12): the WAV merge
                    # runs in a child process so a native crash here can't
                    # take the backend down. The child reports duration +
                    # loopback-mixed status via stdout; the parent parses
                    # it and proceeds as before on success. On crash /
                    # non-zero exit the helper raises RuntimeError, the
                    # except block below stamps the session "Error saving
                    # audio" and we LEAVE the temp WAVs on disk for the
                    # next-launch recovery flow to pick up.
                    duration_s, _, aec_outcome = self._run_finalize_subprocess(
                        mic_wav_path=own.mic_path,
                        loopback_wav_path=loopback_path,
                        output_wav_path=final_path,
                        target_sr=TARGET_SR,
                        loopback_start_offset_s=loopback_start_offset_s,
                        echo_cancellation_enabled=echo_cancellation_requested,
                        channel_attribution_enabled=(
                            channel_attribution_requested),
                        conference_room_mode=own.conference_room_mode,
                    )
                session.audio_path = final_path
                # The child can report success and leave a cut-off file.
                # Called ready, that is what would be transcribed, and the
                # rest of the meeting would be missing without a word. Only
                # where the raw capture is there to do it again from.
                problem = merged_wav_problem(final_path, own.mic_path)
                merge_succeeded = problem is None
                cut_off = bool(problem) and Path(own.mic_path).exists()
                # Subprocess returned successfully — clear the
                # in-progress marker immediately, before any of the
                # (best-effort) integrity checks below run. Anything
                # that goes wrong past this point is a reporting
                # concern, not a "the audio isn't ready yet" one; the
                # WAV is on disk at final_path right now.
                session.finalize_status = "failed" if cut_off else None
                session.finalize_started_at = None
                session.finalize_error = (
                    f"The saved recording is not whole: {problem}. It is put "
                    f"together again when the app next starts."
                    if cut_off else None)
                # NOTE: ended_at is stamped earlier, right after
                # capture.stop() — see the [stop] capture.stop() block
                # above. Finalize's own cost lives here instead, kept
                # separate so it never gets folded into the capture
                # window (see Session.finalize_duration_s).
                finalize_elapsed_s = _t.monotonic() - t
                session.finalize_duration_s = float(finalize_elapsed_s)

                # AEC OUTCOME — persist distinctly for all three cases:
                # not requested / requested+decided / requested+no
                # decision. The last case (child crashed or otherwise
                # didn't emit AEC_RESULT despite the flag being on) must
                # never be indistinguishable from "AEC rejected" or "AEC
                # off" — that exact "unreadable outcome renders as clean"
                # failure mode has bitten this repo before (document
                # hits as "Untitled" sessions; extension posts as "never
                # posted").
                if not echo_cancellation_requested:
                    session.aec_outcome = {"requested": False}
                elif aec_outcome is not None:
                    session.aec_outcome = aec_outcome
                else:
                    session.aec_outcome = {
                        "requested": True,
                        "accepted": None,
                        "reason": "no_decision_returned",
                        "erle_db": None,
                        "residual_delay_ms": None,
                    }
                    logger.warning(
                        f"[finalize-subprocess] AEC was requested for "
                        f"session {session.session_id} but no AEC_RESULT "
                        f"came back from the finalize subprocess — "
                        f"recording outcome as unknown, not as rejected.")

                self._on_status(
                    f"Error saving audio: {session.finalize_error}"
                    if cut_off else "Recording saved. Ready to process.")
                logger.info(
                    f"Audio saved to {final_path} ({duration_s:.1f}s)")
                logger.info(
                    f"[stop] finalize done in {finalize_elapsed_s:.1f}s")

                # STRUCTURED MIRROR of the line above plus the AEC
                # outcome, which otherwise only exists as prose inside
                # the child's mirrored stdout. `aec_outcome` is already
                # the normalised three-case dict (not requested /
                # decided / requested-but-no-decision) computed a few
                # lines up — reuse it rather than re-deriving, so the
                # event can never disagree with what was persisted.
                _aec = session.aec_outcome or {}
                events.emit(
                    events.FINALIZE_COMPLETED,
                    session.session_id,
                    duration_s=float(finalize_elapsed_s),
                    queued=bool(was_queued["v"]),
                    aec_requested=bool(_aec.get("requested")),
                    aec_accepted=_aec.get("accepted"),
                    aec_reason=_aec.get("reason"),
                    erle_db=_aec.get("erle_db"),
                    residual_delay_ms=_aec.get("residual_delay_ms"),
                    channel_attribution_requested=bool(
                        channel_attribution_requested),
                    conference_room_mode=own.conference_room_mode,
                    audio_duration_s=float(duration_s),
                )

                # AUDIO INTEGRITY CHECK — compare the actual WAV
                # duration (returned by finalize_recording_streaming) to
                # the TRUE capture window (ended_at - started_at, where
                # ended_at is now stamped at capture.stop(), NOT after
                # finalize — see the [stop] capture.stop() block above).
                # Silent partial-audio loss has happened in v2.9.0 and
                # earlier (multiple processes contending for the same
                # mic, OneDrive truncating mid-write, etc.) — without
                # this check, a recording with the last 30 minutes of
                # a 1-hour meeting saves with metadata claiming 1 hour
                # and the user only discovers the loss when listening
                # back. Now we tag the session so the UI can warn.
                #
                # Tolerance is 10% — small differences are normal
                # (final-write buffering, sample-rate rounding); 30+%
                # is the failure mode we're guarding against. Because
                # expected_s no longer includes finalize time, a slow
                # (e.g. AEC-enabled) finalize can no longer trip this by
                # itself — it used to: a 278s finalize inflated
                # expected_s enough to fire a false 14%-deficit CRITICAL
                # here even though zero audio was lost.
                session.audio_actual_duration_s = float(duration_s)
                expected_s = (
                    session.ended_at - session.started_at
                ).total_seconds() if session.started_at else 0.0
                session.audio_expected_duration_s = float(expected_s)
                if expected_s > 30.0:
                    # Only check when the recording was substantial
                    # (>30s); short test recordings have too much
                    # noise in the buffer math to be reliable.
                    deficit_ratio = (
                        (expected_s - duration_s) / expected_s
                        if expected_s > 0 else 0.0
                    )
                    if deficit_ratio > 0.10:
                        actual_min = duration_s / 60.0
                        expected_min = expected_s / 60.0
                        lost_min = (expected_s - duration_s) / 60.0
                        # Deliberately NOT "about N min appears to be
                        # missing" as a bare claim — that phrasing was
                        # flatly wrong and alarming when what it actually
                        # measured (pre-fix) was finalize time, not lost
                        # audio. This check now compares against the true
                        # capture window only, and says so, while still
                        # calling out a genuine shortfall plainly.
                        msg = (
                            f"The saved audio ({actual_min:.0f} min) is "
                            f"shorter than the {expected_min:.0f}-min "
                            f"capture window — about {lost_min:.0f} min "
                            f"may not have been captured (a dropped "
                            f"device, contention, or write failure during "
                            f"recording). This does not include the "
                            f"{finalize_elapsed_s / 60.0:.1f}-min "
                            f"finalize/processing step afterward, which "
                            f"is tracked separately and is never counted "
                            f"as missing audio."
                        )
                        session.audio_integrity_warning = msg
                        logger.critical(
                            f"AUDIO_INTEGRITY: session "
                            f"{session.session_id}: actual="
                            f"{duration_s:.1f}s expected={expected_s:.1f}s "
                            f"deficit={deficit_ratio*100:.0f}% "
                            f"finalize_s={finalize_elapsed_s:.1f}")
                    elif duration_s > expected_s * 1.10:
                        # Actual longer than expected — also suspicious
                        # (a stale wav got concatenated maybe). Log but
                        # don't warn user; this case is rarer.
                        logger.warning(
                            f"AUDIO_INTEGRITY: session "
                            f"{session.session_id} wav is longer "
                            f"than wall-clock — actual={duration_s:.1f}s "
                            f"expected={expected_s:.1f}s (possible stale "
                            f"file concat) finalize_s={finalize_elapsed_s:.1f}")

                # Structured mirror. Emitted for EVERY stop, including
                # the short ones the >30s gate above deliberately skips
                # and the healthy ones that log nothing at all — "no
                # AUDIO_INTEGRITY line" currently means both "fine" and
                # "too short to judge" and "the check never ran", and
                # that ambiguity is the thing this file exists to kill.
                try:
                    _ratio = ((expected_s - duration_s) / expected_s
                              if expected_s > 0 else 0.0)
                    if expected_s <= 30.0:
                        _verdict = "not_evaluated_short_recording"
                    elif _ratio > 0.10:
                        _verdict = "deficit"
                    elif duration_s > expected_s * 1.10:
                        _verdict = "excess"
                    else:
                        _verdict = "ok"
                    events.emit(
                        events.AUDIO_INTEGRITY,
                        session.session_id,
                        actual_duration_s=float(duration_s),
                        expected_duration_s=float(expected_s),
                        deficit_ratio=float(_ratio),
                        verdict=_verdict,
                        finalize_duration_s=float(finalize_elapsed_s),
                    )
                except Exception:
                    pass

                # SYNC-INTEGRITY (read-only measurement). Compares each
                # stream's delivered sample count to wall-clock elapsed: a
                # stream that delivered fewer samples than real time fell
                # behind (dropped frames or clock drift), and divergence
                # between the two streams is what knocks diarization out of
                # alignment. We only MEASURE + log/flag — no audio is
                # altered. This is the "measure first" data that tells us
                # whether the heavier timestamp-anchoring correction is
                # actually warranted, and whether echo (if any) is physical
                # bleed vs. a sync artifact.
                #
                # `window` here is the true capture window (ended_at is
                # stamped at capture.stop(), before finalize spawns) —
                # `finalize_s` is logged alongside it so a slow finalize
                # is always legible as its own number, never folded into
                # (and mistaken for) the capture window or mic_gap.
                try:
                    if capture_stats and expected_s > 30.0:
                        msr = max(1, int(capture_stats.get("mic_sr") or 1))
                        lsr = max(1, int(capture_stats.get("loopback_sr") or 1))
                        mic_secs = capture_stats.get("mic_samples", 0) / msr
                        lb_samples = capture_stats.get("loopback_samples", 0)
                        lb_secs = (lb_samples / lsr) if lb_samples else None
                        mic_gap = expected_s - mic_secs
                        mic_ovf = capture_stats.get("mic_overflows", 0)
                        lb_ovf = capture_stats.get("loopback_overflows", 0)
                        lb_drops = capture_stats.get("loopback_drops", 0)
                        offset = loopback_start_offset_s or 0.0
                        drift = (abs(mic_secs - (lb_secs + offset))
                                 if lb_secs is not None else None)
                        logger.info(
                            f"SYNC_INTEGRITY: session {session.session_id} "
                            f"mic={mic_secs:.1f}s "
                            f"lb={('%.1fs' % lb_secs) if lb_secs is not None else 'n/a'} "
                            f"window={expected_s:.1f}s mic_gap={mic_gap:.1f}s "
                            f"drift={('%.1fs' % drift) if drift is not None else 'n/a'} "
                            f"overflows(mic/lb)={mic_ovf}/{lb_ovf} "
                            f"lb_drops={lb_drops} "
                            f"finalize_s={finalize_elapsed_s:.1f}")
                        bits = []
                        if mic_gap > max(2.0, expected_s * 0.02):
                            bits.append(
                                f"mic captured {mic_secs/60:.0f} min of a "
                                f"{expected_s/60:.0f}-min window "
                                f"(~{mic_gap:.0f}s behind real time)")
                        if drift is not None and drift > 2.0:
                            bits.append(
                                f"mic and system-audio tracks drifted "
                                f"~{drift:.0f}s apart")
                        if mic_ovf + lb_ovf > 0:
                            bits.append(
                                f"{mic_ovf + lb_ovf} buffer overflow(s) during capture")
                        if lb_drops > 0:
                            bits.append(
                                f"{lb_drops} block(s) of system audio could "
                                f"not be written in time and are silence")
                        if bits:
                            session.sync_warning = (
                                "Sync integrity: " + "; ".join(bits) + ".")
                            logger.warning(
                                f"SYNC_INTEGRITY WARNING: session "
                                f"{session.session_id}: "
                                f"{session.sync_warning}")
                except Exception as e:
                    logger.warning(f"sync-integrity measurement failed: {e}")

                # OTHER PARTICIPANTS NOT RECORDED. A meeting whose system
                # audio never arrived used to reach the Sessions list with
                # no warning at all: lb=0 made drift "n/a", so the sync
                # check above had nothing to say (field log 2026-09-15:
                # "lb=n/a … mic=1505.8s", then silence), and a one-sided
                # transcript read exactly like a meeting in which one
                # person spoke. Its own field rather than a clause in
                # sync_warning — that one is an informational measurement;
                # this changes what every artifact of the meeting means.
                # Outside the >30 s gate: a short call missing the other
                # side is missing it all the same. Without stats, only a
                # KNOWN open failure is reported — no stats is not
                # evidence that nothing arrived.
                try:
                    from core.capture_health import (
                        missing_system_audio_warning,
                        partial_system_audio_warning)
                    open_error = (
                        getattr(own.capture, "loopback_error", None)
                        or _missing_output_error(own.missing_output))
                    if capture_stats is not None or open_error:
                        session.capture_warning = missing_system_audio_warning(
                            system_configured=bool(
                                own.loopback_path or own.missing_output),
                            system_samples=int(
                                (capture_stats or {}).get(
                                    "loopback_samples", 0) or 0),
                            system_open_error=open_error)
                    # Some system audio arrived, then the stream went
                    # down for part of the meeting (field data
                    # 2026-12-18: 496 s of 1890 s). Not "never recorded",
                    # so the check above is silent; the session still
                    # has to say that a stretch is one-sided.
                    if (not session.capture_warning
                            and own.loopback_path is not None):
                        session.capture_warning = partial_system_audio_warning(
                            system_lost_s=float(
                                (capture_stats or {}).get(
                                    "loopback_lost_s", 0.0) or 0.0))
                    if session.capture_warning:
                        logger.warning(
                            f"CAPTURE WARNING: session {session.session_id}: "
                            f"{session.capture_warning}")
                except Exception as e:
                    logger.warning(f"missing-audio check failed: {e}")

                # capture.stopped — the per-stream telemetry, emitted
                # unconditionally rather than behind the >30s gate the
                # human SYNC_INTEGRITY line uses. Computed from the same
                # `capture_stats` snapshot taken before the teardown.
                self._emit_capture_stopped(
                    session, capture_stats, expected_s,
                    loopback_start_offset_s, finalize_elapsed_s)
            except Exception as e:
                finalize_elapsed_s = _t.monotonic() - t
                logger.exception(
                    f"[stop] finalize failed after {finalize_elapsed_s:.1f}s")
                # `type(e).__name__`, deliberately NOT str(e): finalize
                # errors routinely embed the WAV's absolute path, which
                # carries the user's account name. The full message is
                # already in backend.log and in session.finalize_error;
                # this file is the one that gets handed to strangers.
                events.emit(
                    events.FINALIZE_FAILED,
                    session.session_id,
                    duration_s=float(finalize_elapsed_s),
                    queued=bool(was_queued["v"]),
                    error_type=type(e).__name__,
                    aec_requested=bool(echo_cancellation_requested),
                )
                self._emit_capture_stopped(
                    session, capture_stats,
                    ((session.ended_at - session.started_at).total_seconds()
                     if session.started_at and session.ended_at else 0.0),
                    loopback_start_offset_s, finalize_elapsed_s)
                self._on_status(f"Error saving audio: {e}")
                session.finalize_duration_s = float(finalize_elapsed_s)
                # Record the failure distinctly from "still finalizing"
                # and from "genuinely missing" — see Session.finalize_
                # status. finalize_started_at is deliberately LEFT set
                # here (not cleared) so a caller can still see when the
                # doomed attempt began; finalize_error carries the
                # reason /sessions/{id}/process must surface instead of
                # the generic "audio is missing" message.
                session.finalize_status = "failed"
                session.finalize_error = str(e)
                if echo_cancellation_requested:
                    # The whole finalize subprocess failed/crashed before
                    # any AEC_RESULT could come back — record that
                    # distinctly from both "not requested" and "AEC
                    # rejected the mic": neither is true here.
                    session.aec_outcome = {
                        "requested": True,
                        "accepted": None,
                        "reason": "finalize_subprocess_failed",
                        "erle_db": None,
                        "residual_delay_ms": None,
                    }
                else:
                    session.aec_outcome = {"requested": False}
            finally:
                # Delete the raw capture ONLY when the merge returned AND
                # what it left behind reads back as the whole recording.
                #
                # ``session.audio_path`` being set proves nothing (it is
                # stamped at start, so recovery has a target), and
                # neither does a file existing there: a merge that was
                # killed or ran out of disk used to leave one, 44 bytes
                # in the worst case, and the only complete copy of the
                # meeting was then deleted on the strength of it. When
                # there is any doubt the temps stay and the next launch
                # recovers from them. KEEP_AUDIO_TEMPS=1 preserves them
                # either way, for measure_aec.py.
                keep_temps = os.environ.get("KEEP_AUDIO_TEMPS") == "1"
                if merge_succeeded and not keep_temps:
                    for temp in (own.mic_path, loopback_path):
                        if temp and Path(temp).exists():
                            try:
                                Path(temp).unlink()
                            except OSError:
                                pass
                elif keep_temps:
                    logger.info(
                        "[stop] KEEP_AUDIO_TEMPS=1 set — preserving "
                        f"{own.mic_path} + {loopback_path}")
                elif not merge_succeeded:
                    logger.warning(
                        f"[stop] {session.audio_path} is not the whole "
                        f"recording — preserving temps for recovery: "
                        f"{own.mic_path} + {loopback_path}")
        elif session and own.chunk_count == 0:
            logger.warning("Recording stopped with no audio chunks captured.")
            self._on_status("No audio was captured. Try again.")

        # Clear the shared fields ONLY if they still hold this
        # recording's values. When a back-to-back meeting started during
        # this stop's finalize they hold THAT meeting's — and nulling
        # them is how meeting C was lost without an error on 2026-09-15.
        self._clear_if_still_ours("_wav_temp_path", own.mic_path)
        self._clear_if_still_ours("_loopback_temp_path", own.loopback_path)
        self._stop_session_log(own)
        logger.info(
            f"[stop] complete in {_t.monotonic()-stop_t0:.1f}s")
        return session

    def _live_initial_prompt(self) -> str:
        """The glossary bias for the live path.

        Same source as the batch pass (see process_session, which builds
        this for core/transcription.py). Best-effort and silent on
        failure: a broken glossary must degrade the live transcript to
        unbiased decoding, never stop a recording from starting.
        """
        if self.terminology is None:
            return ""
        try:
            return self.terminology.build_initial_prompt() or ""
        except Exception as e:  # noqa: BLE001
            logger.debug(f"live glossary prompt unavailable: {e}")
            return ""

    async def process_session(self, session: Optional[Session] = None) -> Session:
        # DATA-LOSS FIX (field repro 2026-06-15): every reference inside
        # this method used to read `self._session`. If a NEW recording
        # started while this process_session() was awaiting transcribe /
        # diarize, start_recording would do `self._session = Session(new)`
        # and the in-flight pipeline would silently switch to operating
        # on the WRONG session — the new recording's session object got
        # the previous meeting's transcript, and the original meeting's
        # WAV got overwritten by the new meeting's audio when stop_
        # recording later finalized through the now-aliased reference.
        # Field repro on 2026-06-15: VDL Training (56105413) had its
        # session_56105413.wav overwritten by the next meeting's 32-min
        # audio, and the Hooli session ended up with VDL's transcript +
        # summary attached. Hooli's session log carries the smoking gun:
        #   [stop] finalize_recording_streaming → ...\session_56105413.wav
        # written from inside Hooli's stop, because Hooli's `_session`
        # had been reassigned to VDL by the auto-process path that ran
        # while Hooli was still recording.
        #
        # The fix is to never read `self._session` here — the caller
        # passes the exact session to process. The optional default
        # keeps backwards compatibility for any direct call site, but
        # both call sites in server.py now pass the session explicitly.
        if session is None:
            session = self._session
        if session and session.audio_path_not_used and not session.audio_path:
            raise RuntimeError(
                "This meeting points to an audio file outside the "
                "recordings folder, so it is not opened. Move the file "
                "into the recordings folder, or import it.")
        if not session or not session.audio_path:
            raise RuntimeError("No recorded session to process.")
        if not self.can_process:
            # Ask WHY rather than asserting the most alarming guess.
            #
            # This used to say "Add API keys in File > Settings and
            # restart the app" for every case, because this service can
            # only see whether the engine objects exist. It cannot tell
            # "still loading" from "no keys" from "the load raised" — and
            # in the field it told someone with correct keys to re-enter
            # them and restart, three minutes before the same recording
            # processed perfectly (2026-09-09). Diagnosing a state you
            # cannot observe is how a temporary condition gets reported
            # as a permanent misconfiguration.
            raise RuntimeError(self._model_unavailable_reason())

        # READ-SIDE CLOUD-CONTENTION FIX (v2.12.0, field repro 2026-06-26):
        # Stream-copy the WAV to a LOCAL-only scratch path before any ML
        # read touches it. ``_ensure_audio_available`` (kept for callers
        # that don't need the full copy) does a single hydration read;
        # that wasn't enough — two backend segfaults today crashed in
        # the read side after hydration "succeeded," because the cloud
        # sync filter driver intermittently returns ENOENT or partial
        # reads while it negotiates the file's state. Working from a
        # local copy makes the entire ML pipeline immune to that
        # contention class. The local copy is purged in the ``finally``
        # below so disk doesn't grow over time.
        local_audio_path = await asyncio.to_thread(
            _copy_audio_to_local_for_processing,
            session.audio_path, session.session_id,
        )
        try:
            self._on_status("__stage:transcribe:active__")
            if media_import.needs_extraction(session.audio_path):
                await asyncio.to_thread(
                    self._keep_as_wav, session, local_audio_path)
            # Bias Whisper toward the user's domain vocabulary when a glossary
            # is configured. Best-effort — any failure building the prompt
            # falls back to plain transcription.
            initial_prompt = ""
            if self.terminology is not None:
                try:
                    initial_prompt = self.terminology.build_initial_prompt()
                except Exception as e:
                    logger.warning(f"terminology initial_prompt build failed: {e}")
            raw_segments = await self._transcription.transcribe(
                local_audio_path, initial_prompt=initial_prompt,
                language=getattr(
                    self._settings, "whisper_language", "en") or "en")

            if not raw_segments:
                self._on_status("Transcription produced no output. Check audio quality.")
                return session

            # Post-transcription correction of known mis-hears (Genesys,
            # CCaaS, UCCX, MEDDIC, ...) so the canonical spelling propagates
            # into every downstream extraction. Best-effort per segment.
            if self.terminology is not None:
                try:
                    for raw in raw_segments:
                        raw["text"] = self.terminology.apply_corrections(
                            raw.get("text", ""))
                except Exception as e:
                    logger.warning(f"terminology correction pass failed: {e}")

            self._on_status("__stage:transcribe:done____stage:diarize:active__")
            # Channel-attribution sidecar lookup. Deliberately keyed off
            # session.audio_path (the CANONICAL path in recordings_dir,
            # where finalize wrote the sidecar) and NOT
            # local_audio_path, which is the %TEMP% scratch copy of the
            # WAV alone. Returns None for every session recorded before
            # this feature shipped, and for any unreadable/malformed
            # file — both of which degrade to today's voice-only
            # diarization with no error.
            attribution = self._load_channel_attribution(session)
            diarization_turns = await self._diarization.diarize(
                local_audio_path, channel_attribution=attribution)

            self._on_status("__stage:diarize:done____stage:speakers:active__")
            attributed = DiarizationEngine.assign_speakers(raw_segments, diarization_turns)

            # REPLACE, don't append. process_session must be idempotent: re-
            # transcribing a session (recovery, re-process) has to produce a
            # transcript for THIS audio only, not concatenate onto whatever
            # was there before. Appending is what let two meetings merge into
            # one session (the wrong transcript got tacked onto the right one,
            # then summarized as a blend). Clear segments + speakers first so
            # the result reflects exactly this diarization pass.
            session.segments = []
            session.speakers = {}
            for raw in attributed:
                speaker = session.get_or_create_speaker(raw["speaker_id"])
                self._name_owner_speaker(speaker)
                segment = Segment(
                    speaker_id=speaker.speaker_id,
                    start=raw["start"],
                    end=raw["end"],
                    text=raw["text"],
                )
                session.segments.append(segment)

            # Speaker fingerprinting: compute per-speaker centroid embeddings
            # from the diarization turns, then look up matches in the
            # persistent profile store. Best-effort — any failure here is
            # logged and the session is still saved with bare SPEAKER_XX
            # labels (i.e. v1 behaviour). Reads through ``local_audio_path``
            # so it gets the same cloud-contention immunity.
            try:
                self._fingerprint_speakers(
                    diarization_turns, session,
                    audio_path_override=local_audio_path,
                )
            except Exception as e:
                logger.exception(f"Speaker fingerprinting failed: {e}")

            self._on_status("Processing complete.")
            logger.info(f"Session {session.session_id} processing complete.")
            return session
        finally:
            # Always clean up the local working copy. A future re-process
            # re-copies from the canonical (cloud-side) audio_path, so
            # leaving the scratch on disk would just bloat %TEMP%.
            await asyncio.to_thread(
                _purge_processing_temp, session.session_id)

    def _keep_as_wav(self, session: Session, local_copy: str) -> None:
        """Turn a recording that is not a WAV, such as the Android
        companion's .m4a, into one, as an import does: ``local_copy`` for
        this run, and one in the recordings folder for whatever reads the
        voices later. libsndfile can't open an .m4a. The original stays."""
        wav = (Path(self._settings.recordings_dir)
               / f"session_{checked_session_id(session.session_id)}.wav")
        length = media_import.wav_duration(wav)
        if not length:
            try:
                length = media_import.extract_audio(local_copy, wav).duration_s
            except ValueError as e:
                logger.warning("Session %s: %s", session.session_id, e)
                raise RuntimeError(
                    f"{Path(session.audio_path or '').name} couldn't be "
                    f"opened as a sound recording. It may still be syncing, "
                    f"or be damaged.") from e
        _copy_audio_to_local_for_processing(str(wav), session.session_id)
        session.audio_path = str(wav)
        session.audio_actual_duration_s = length

    @staticmethod
    def _emit_capture_stopped(
        session: Session,
        capture_stats: Optional[dict],
        expected_s: float,
        loopback_start_offset_s: Optional[float],
        finalize_elapsed_s: float,
    ) -> None:
        """One ``capture.stopped`` event with the per-stream numbers.

        Same arithmetic as the SYNC_INTEGRITY log line, minus its
        ``expected_s > 30`` gate — a 20-second test recording that drops
        half its frames is exactly the kind of thing you want a machine
        to be able to see. ``capture_stats`` is None when the capture
        object was already gone; that is recorded as a state, not
        silently skipped."""
        try:
            stats = capture_stats or {}
            msr = int(stats.get("mic_sr") or 0)
            lsr = int(stats.get("loopback_sr") or 0)
            mic_samples = int(stats.get("mic_samples") or 0)
            lb_samples = int(stats.get("loopback_samples") or 0)
            mic_secs = (mic_samples / msr) if msr > 0 else None
            lb_secs = (lb_samples / lsr) if (lsr > 0 and lb_samples) else None
            offset = loopback_start_offset_s or 0.0
            drift = (abs(mic_secs - (lb_secs + offset))
                     if (mic_secs is not None and lb_secs is not None)
                     else None)
            events.emit(
                events.CAPTURE_STOPPED,
                session.session_id if session else None,
                stats_available=bool(capture_stats),
                capture_window_s=float(expected_s or 0.0),
                mic_seconds=mic_secs,
                loopback_seconds=lb_secs,
                mic_sample_rate=msr or None,
                loopback_sample_rate=lsr or None,
                mic_overflows=int(stats.get("mic_overflows") or 0),
                loopback_overflows=int(stats.get("loopback_overflows") or 0),
                # Blocks that reached no file at all — distinct from an
                # overflow, which keeps the newest audio.
                loopback_drops=int(stats.get("loopback_drops") or 0),
                loopback_gap_filled_s=float(
                    stats.get("loopback_gap_filled_s") or 0.0),
                # The native macOS stream stopped delivering: how often
                # it was reopened, how many attempts failed, how long
                # the recording went without system audio because of it,
                # and what macOS said. A meeting that lost the other
                # side mid-call is answerable from this one event.
                loopback_restarts=int(stats.get("loopback_restarts") or 0),
                loopback_reopen_failures=int(
                    stats.get("loopback_reopen_failures") or 0),
                loopback_lost_s=float(stats.get("loopback_lost_s") or 0.0),
                loopback_stop_reason=stats.get("loopback_stop_reason"),
                mic_gap_s=((expected_s - mic_secs)
                           if mic_secs is not None else None),
                drift_s=drift,
                loopback_start_offset_s=loopback_start_offset_s,
                finalize_duration_s=float(finalize_elapsed_s or 0.0),
            )
        except Exception:
            pass

    @staticmethod
    def _load_channel_attribution(session: Session) -> Optional[dict]:
        """Read this session's channel-attribution sidecar, or None.

        None is the normal, expected answer in several cases and NONE of
        them is an error: the feature is switched off, the session
        predates the sidecar, finalize stood down (mic-only, conference
        room, speakerphone), or the file is unreadable. Every one of
        them means "diarize by voice alone, exactly as before"."""
        doc = None
        load_state = "loaded"
        try:
            from core.channel_attribution import load_sidecar_for_audio
            doc = load_sidecar_for_audio(session.audio_path)
            if doc is None:
                load_state = "absent"
        except Exception as e:
            load_state = "unreadable"
            logger.warning(
                f"Could not load channel-attribution sidecar for "
                f"{session.session_id}: {e} — diarizing by voice alone")

        # This is the ONE place in the parent process that holds the
        # attribution verdict for a session, and the verdict decides
        # whether diarization gets ground truth or guesses. "No sidecar"
        # and "sidecar says stand down" and "sidecar is trusted" all
        # look identical downstream, so record which one it was.
        try:
            summary = (doc or {}).get("summary") or {}
            events.emit(
                events.CHANNEL_ATTRIBUTION,
                session.session_id,
                state=load_state,
                usable=summary.get("usable"),
                stand_down_reason=summary.get("stand_down_reason"),
                overall_confidence=summary.get("overall_confidence"),
                overlap_fraction=summary.get("overlap_fraction"),
                mic_fraction=summary.get("mic_fraction"),
                loopback_fraction=summary.get("loopback_fraction"),
                silence_fraction=summary.get("silence_fraction"),
                mean_mic_confidence=summary.get("mean_mic_confidence"),
                span_count=summary.get("span_count"),
                loopback_present=(doc or {}).get("loopback_present"),
                conference_room_mode=(doc or {}).get("conference_room_mode"),
                aec_applied=(doc or {}).get("aec_applied"),
                alignment=(doc or {}).get("alignment"),
            )
        except Exception:
            pass
        return doc

    @staticmethod
    def _name_owner_speaker(speaker) -> None:
        """Give the channel-confirmed user speaker a readable name.

        The speaker_id itself is the app's existing identity string for
        "the user's own mic" (core.live_transcriber.SPEAKER_YOU, which
        the live transcript already publishes) — this only replaces the
        raw label with the badge text the live preview shows, and only
        while the speaker is still unnamed. It never overwrites a real
        name: `_fingerprint_speakers` below matches this speaker's
        centroid against the known-speakers store
        (services/speaker_profile_service.py) and replaces this with the
        user's actual name when it recognises them. That store, not
        anything here, is where the user's identity lives."""
        try:
            from core.channel_attribution import (
                OWNER_SPEAKER_DISPLAY_NAME, OWNER_SPEAKER_LABEL,
            )
        except Exception:  # pragma: no cover - defensive
            return
        if (speaker.speaker_id == OWNER_SPEAKER_LABEL
                and speaker.display_name == OWNER_SPEAKER_LABEL):
            speaker.display_name = OWNER_SPEAKER_DISPLAY_NAME

    def _fingerprint_speakers(
        self, diarization_turns: List[dict],
        session: Optional[Session] = None,
        audio_path_override: Optional[str] = None,
    ) -> None:
        """Extract per-speaker centroids from the audio + diarization
        turns, attach them to each Speaker object, and apply any matches
        from the persistent profile store as auto-renames awaiting user
        confirmation.

        Called from process_session() after segments + speakers are
        populated. Takes the session as an explicit parameter — same
        data-loss-bug rationale as process_session above; never read
        self._session here, that race is exactly how the 2026-06-15
        VDL/Hooli meeting overwrite happened. Safe to call when
        self._profile_service is None (skips matching, still computes +
        stores embeddings so a future session can match them later if
        profiling gets enabled).

        ``audio_path_override`` lets the caller pin the actual file
        path the centroid extractor reads from — process_session passes
        the local-scratch working copy here so fingerprinting reads
        through the same cloud-contention-immune path as transcribe +
        diarize."""
        if session is None:
            session = self._session
        if not session or not session.audio_path:
            return

        # Lazy import — avoids paying the speechbrain import cost on
        # backends that never run processing (e.g. settings-only restarts).
        from core.speaker_embeddings import (
            extract_speaker_centroids, is_available,
        )
        if not is_available():
            return

        # Group diarization turns by speaker label.
        turns_by_speaker: dict[str, list[tuple[float, float]]] = {}
        for turn in diarization_turns:
            label = turn.get("speaker") or turn.get("speaker_id")
            if not label:
                continue
            turns_by_speaker.setdefault(label, []).append(
                (float(turn["start"]), float(turn["end"]))
            )

        audio_for_centroids = audio_path_override or session.audio_path
        centroids = extract_speaker_centroids(
            audio_for_centroids, turns_by_speaker,
        )
        if not centroids:
            return

        for speaker_id, centroid in centroids.items():
            speaker = session.speakers.get(speaker_id)
            if speaker is None:
                continue
            speaker.embedding = [float(x) for x in centroid.tolist()]

            # Profile lookup. The threshold is intentionally on the
            # service side (configurable centrally) rather than per-call
            # so the same cutoff applies to UI hints later.
            if self._profile_service is None:
                continue
            match = self._profile_service.find_match(centroid)
            if match is None:
                continue
            profile, similarity = match
            speaker.profile_id = profile.profile_id
            speaker.match_confidence = similarity
            speaker.match_confirmed = False  # user confirms in UI
            # Set the display name optimistically — the UI shows a
            # "(87%) confirm?" badge so the user knows it's an auto-match.
            speaker.display_name = profile.display_name
            logger.info(
                f"Auto-matched {speaker_id} → {profile.display_name} "
                f"(similarity={similarity:.2f})")

    # ── Auto-stop watchdog ──────────────────────────────────────────
    #
    # Caller (server.py /recording/status handler) invokes
    # watchdog_tick() on every poll. We compute the current set of
    # active warnings against settings and return them. The server is
    # responsible for actually stopping the recording (via
    # stop_recording) when watchdog_tick reports an `auto_stopped` code
    # — the watchdog itself stays in a pure-evaluation role so the
    # logic is easy to test and doesn't fight the asyncio event loop
    # over who owns the recording lifecycle.

    def get_warnings(self) -> List[dict]:
        """Read-only accessor for the latest warning set. Cheap; no
        recomputation. Server.py exposes this through /recording/status
        so the frontend renders banners + native notifications."""
        with self._watchdog_lock:
            return [dict(w) for w in self._watchdog_warnings]

    # ── Capture-confidence meters ───────────────────────────────────
    #
    # Cheap, pure read of state that _on_audio_chunk / _on_loopback_chunk
    # already maintain — no locks beyond a plain attribute read (these
    # are simple float/datetime assignments from a single producer
    # thread each; torn reads would at worst show one stale tick, never
    # a crash). Server.py's /recording/status calls this on every poll,
    # same pattern as watchdog_tick().
    #
    # IMPORTANT: silence is not failure. A muted mic, or a meeting where
    # only the far end is talking, is the "silent" state and must NEVER
    # produce capture_warning — only genuine absence of chunks (the
    # stream stopped arriving entirely) does. Getting this wrong trains
    # the user to ignore the warning that actually matters.
    def get_capture_levels(self) -> dict:
        """Return the live mic/system capture-confidence snapshot:

            {
              "mic_level": float,             # 0.0-1.0 meter width
              "system_level": float,          # 0.0-1.0 meter width
              "mic_state": "flowing"|"silent"|"dead",
              "system_state": "flowing"|"silent"|"dead"|None,
              "capture_warning": str | None,
            }

        system_state/system_level are None/0.0 when this recording has
        no system-audio device configured at all (self._loopback_temp_path
        is None) — that's a deliberate choice not to record, not a
        capture failure, so it must read as "not applicable", never as
        "dead".
        """
        if not self._recording:
            return {
                "mic_level": 0.0,
                "system_level": 0.0,
                "mic_state": "dead",
                "system_state": None,
                "capture_warning": None,
                "capture_warning_code": None,
            }

        now = self._now()
        missing_output = _missing_output_error(
            getattr(self, "_missing_output", ""))
        system_configured = bool(
            getattr(self, "_loopback_temp_path", None) or missing_output)

        mic_state = _stream_state(self._last_chunk_at, self._last_mic_audio_at, now)
        mic_level = _rms_to_level(self._mic_level_ema)

        if system_configured:
            system_state = _stream_state(
                self._last_loopback_chunk_at, self._last_loopback_audio_at, now)
            system_level = _rms_to_level(self._loopback_level_ema)
        else:
            system_state = None
            system_level = 0.0

        # capture_warning: only for a stream that is genuinely dead (no
        # chunks at all) for longer than the actionable threshold, past
        # the post-start grace period. Deliberately independent of
        # mic_state/system_state's shorter STREAM_DEAD_S so the meter
        # itself is responsive while the banner stays conservative.
        # WHAT to say, and WHEN, lives in core/capture_health (pure,
        # tested without PortAudio). The case it exists for: system audio
        # that FAILED TO OPEN used to be reported only after 45 s of
        # "silence", as "may have stopped — try restarting", and only on
        # the Record tab — so a meeting on 2026-09-15 was recorded
        # mic-only end to end. A refused open is now reported at once,
        # with its cause, and with a stable code the UI turns into one
        # notification that reaches the user wherever they are.
        from core.capture_health import live_capture_issue

        started_at = self._session.started_at if self._session else None
        elapsed_s = (now - started_at).total_seconds() if started_at else 0.0
        issue = live_capture_issue(
            elapsed_s=elapsed_s,
            mic_silent_for_s=(
                (now - self._last_chunk_at).total_seconds()
                if self._last_chunk_at else None),
            system_configured=system_configured,
            system_open_error=(
                getattr(self._capture, "loopback_error", None)
                or missing_output),
            system_silent_for_s=(
                (now - self._last_loopback_chunk_at).total_seconds()
                if self._last_loopback_chunk_at else None),
            platform=sys.platform,
            grace_s=CAPTURE_WARNING_GRACE_S,
            dead_after_s=CAPTURE_WARNING_DEAD_S,
        )

        return {
            "mic_level": mic_level,
            "system_level": system_level,
            "mic_state": mic_state,
            "system_state": system_state,
            "capture_warning": issue.message if issue else None,
            "capture_warning_code": issue.code if issue else None,
        }

    #: Local time minus UTC when this recording started. None before the
    #: first one.
    _utc_offset: Optional[timedelta] = None
    #: When CAPTURE_STALLED was last logged for the stall in progress.
    _stall_logged_at: Optional[datetime] = None

    def _now(self) -> datetime:
        """Local time as the clock on the wall showed it when this
        recording started. ``datetime.now()`` jumps when daylight saving
        begins or the laptop changes time zone, and the timers below then
        read an hour of silence, or of recording, that never happened,
        and stop the meeting."""
        if self._utc_offset is None:
            return datetime.now()
        return (datetime.now(timezone.utc).replace(tzinfo=None)
                + self._utc_offset)

    def watchdog_tick(self) -> dict:
        """Re-evaluate every watchdog condition against the current
        recording state + Settings, update the cached warning list,
        and return a decision dict:

            {"warnings": [...], "should_auto_stop": bool, "reason": str}

        Caller uses should_auto_stop to decide whether to invoke
        stop_recording. Returns an empty / no-op dict when no recording
        is active.
        """
        if not self._recording:
            with self._watchdog_lock:
                self._watchdog_warnings = []
            return {"warnings": [], "should_auto_stop": False,
                    "reason": "", "session_id": None}

        s = self._settings
        now = self._now()
        # Which recording this verdict is about. The caller hands it back
        # to stop_recording(), so a verdict that arrives late cannot stop
        # the meeting that started after it.
        session_id = self._session.session_id if self._session else None
        warnings: List[dict] = []
        should_stop = False
        stop_reason = ""

        # Hard cap — user-configurable safety net. Default 4 hours.
        # 0 = disabled (but the absolute cap below still applies).
        hard_cap_h = max(0, getattr(s, "hard_cap_hours", 0))
        # We need the recording start time. Fall back to session.started_at
        # since RecordingService doesn't track it independently.
        started_at = (self._session.started_at if self._session else None)
        if started_at and hard_cap_h > 0:
            elapsed_h = (now - started_at).total_seconds() / 3600.0
            if elapsed_h >= hard_cap_h:
                should_stop = True
                stop_reason = "hard_cap"
                warnings.append({
                    "code": "hard_cap_hit",
                    "message": (
                        f"Recording auto-stopped at the {hard_cap_h}-hour "
                        f"hard cap. Change in Settings → Workflow."),
                    "since_seconds": int(elapsed_h * 3600),
                })

        # ABSOLUTE CAP — independent of user settings, cannot be
        # disabled. After an incident where an orphan backend recorded
        # 4h17m of audio across multiple meetings, we enforce a system-
        # wide ceiling that triggers regardless of what the user has
        # configured. 6 hours is generous (longest legit meeting we've
        # seen is ~3.5 hours) but tight enough that any "the recording
        # ran all day" scenario hits this wall.
        ABSOLUTE_CAP_HOURS = 6
        if started_at and not should_stop:
            elapsed_h = (now - started_at).total_seconds() / 3600.0
            if elapsed_h >= ABSOLUTE_CAP_HOURS:
                should_stop = True
                stop_reason = "absolute_cap"
                warnings.append({
                    "code": "absolute_cap_hit",
                    "message": (
                        f"Recording stopped at the {ABSOLUTE_CAP_HOURS}-hour "
                        f"absolute system maximum. This cannot be disabled. "
                        f"If you genuinely need longer recordings, please "
                        f"contact the developer — this limit exists to "
                        f"prevent runaway capture in failure scenarios."),
                    "since_seconds": int(elapsed_h * 3600),
                })
                logger.critical(
                    f"ABSOLUTE_CAP fired at {elapsed_h:.2f}h — "
                    f"stopping recording regardless of user settings")

        # Capture-stall detector: how long since ANY audio chunk reached
        # the WAV writer? Distinct from dead-air (which is "no SPEECH
        # detected"). This catches the failure mode where the capture
        # device went away, the WAV file got locked, OneDrive flipped
        # the file cloud-only, or any other silent break in the path.
        # Chunks arrive at ~10 Hz during normal capture; 30s with no
        # chunks at all means something is wrong.
        if self._last_chunk_at is not None and started_at:
            chunk_silence_s = int(
                (now - self._last_chunk_at).total_seconds())
            elapsed_recording_s = (now - started_at).total_seconds()
            # Grace period for the first ~5s after start_recording —
            # capture spin-up can take a moment.
            if elapsed_recording_s > 5 and chunk_silence_s >= 30:
                warnings.append({
                    "code": "capture_stalled",
                    "message": (
                        f"No audio captured for {chunk_silence_s}s. "
                        f"Recording is RUNNING but data is NOT reaching "
                        f"the file. Check your microphone, then stop and "
                        f"restart the recording."),
                    "since_seconds": chunk_silence_s,
                })
                # Once a minute: this runs on every status poll, and one
                # stalled meeting used to fill the log with nothing else.
                if (self._stall_logged_at is None
                        or (now - self._stall_logged_at).total_seconds()
                        >= 60):
                    self._stall_logged_at = now
                    logger.critical(
                        f"CAPTURE_STALLED: no audio chunks for "
                        f"{chunk_silence_s}s during active recording")
            else:
                self._stall_logged_at = None

        # Dead-air: how long since the last chunk above the silence floor.
        if self._last_speech_at:
            silence_s = int((now - self._last_speech_at).total_seconds())
        else:
            silence_s = 0

        silence_warn_min = max(0, getattr(s, "silence_warn_min", 0))
        silence_stop_min = max(0, getattr(s, "silence_stop_min", 0))

        if (silence_stop_min > 0 and not should_stop
                and silence_s >= silence_stop_min * 60):
            should_stop = True
            stop_reason = "dead_air"
            warnings.append({
                "code": "dead_air_stop",
                "message": (
                    f"Recording auto-stopped — no speech detected for "
                    f"{silence_stop_min} minute"
                    f"{'s' if silence_stop_min != 1 else ''}."),
                "since_seconds": silence_s,
            })
        elif silence_warn_min > 0 and silence_s >= silence_warn_min * 60:
            warnings.append({
                "code": "dead_air",
                "message": (
                    f"No speech detected for {silence_s // 60} minute"
                    f"{'s' if silence_s // 60 != 1 else ''}. "
                    f"Did the meeting end?"),
                "since_seconds": silence_s,
            })

        # Meeting overrun (only meaningful when we have a scheduled end).
        if self._meeting_scheduled_end is not None:
            overrun_s = int((now - self._meeting_scheduled_end).total_seconds())
            if overrun_s > 0:
                overrun_warn_min = max(0, getattr(s, "overrun_warn_min", 0))
                overrun_stop_min = max(0, getattr(s, "overrun_stop_min", 0))
                if (overrun_stop_min > 0 and not should_stop
                        and overrun_s >= overrun_stop_min * 60):
                    should_stop = True
                    stop_reason = "meeting_overrun"
                    warnings.append({
                        "code": "meeting_overrun_stop",
                        "message": (
                            f"Recording auto-stopped — your scheduled "
                            f"meeting ended {overrun_s // 60} minute"
                            f"{'s' if overrun_s // 60 != 1 else ''} ago."),
                        "since_seconds": overrun_s,
                    })
                elif overrun_warn_min > 0 and overrun_s >= overrun_warn_min * 60:
                    warnings.append({
                        "code": "meeting_overrun",
                        "message": (
                            f"Your scheduled meeting ended "
                            f"{overrun_s // 60} minute"
                            f"{'s' if overrun_s // 60 != 1 else ''} ago. "
                            f"Still recording."),
                        "since_seconds": overrun_s,
                    })

        with self._watchdog_lock:
            self._watchdog_warnings = warnings

        # Diagnostic log — rate-limited to once a minute. Lets us
        # reconstruct why the watchdog did or didn't fire when a user
        # reports "it never auto-stopped". Format is greppable.
        log_due = (
            self._watchdog_last_log_at is None
            or (now - self._watchdog_last_log_at).total_seconds() >= 60
        )
        if log_due:
            self._watchdog_last_log_at = now
            last_speech_age = (
                int((now - self._last_speech_at).total_seconds())
                if self._last_speech_at else None
            )
            logger.info(
                f"watchdog: silence_s={silence_s} "
                f"last_speech_age={last_speech_age} "
                f"loopback_ema={self._loopback_level_ema:.4f} "
                f"silence_warn_min={silence_warn_min} "
                f"silence_stop_min={silence_stop_min} "
                f"should_stop={should_stop} reason={stop_reason!r}")

        return {
            "warnings": warnings,
            "should_auto_stop": should_stop,
            "reason": stop_reason,
            "session_id": session_id,
        }

    def _on_audio_chunk(self, chunk: np.ndarray) -> None:
        if not self._recording:
            return
        mono = chunk.mean(axis=0) if chunk.ndim > 1 else chunk
        with self._chunks_lock:
            if self._wav_writer is not None:
                # Disk write keeps the original capture sample rate so the
                # final merge / Whisper-on-stop pipeline sees full-fidelity
                # audio. Live transcription gets a 16 kHz copy below since
                # faster-whisper's input is hardcoded to 16 kHz.
                self._wav_writer.write(mono)
                self._chunk_count += 1
                self._last_chunk_at = self._now()
        # Auto-stop watchdog input: track the most recent moment we heard
        # speech-level audio on the MIC. The loopback path
        # (_on_loopback_chunk) feeds the same _last_speech_at so the
        # far-end participants keep the room "alive" even when the user
        # mutes their own mic. Calibrated for the typical mic noise
        # floor — too aggressive a threshold treats background-fan noise
        # as speech and the watchdog never fires; too loose treats
        # whispered speech as silence and the watchdog fires while the
        # user is still talking.
        try:
            rms = float(np.sqrt(np.mean(mono * mono))) if len(mono) else 0.0
            now = self._now()
            if not np.isfinite(rms):
                rms = 0.0   # one bad block would stay in the average
            if rms > SILENCE_RMS_FLOOR:
                self._last_speech_at = now
                self._last_mic_audio_at = now
            # Capture-confidence meter: same EMA smoothing as the
            # existing loopback level (_loopback_level_ema), fed from
            # the RMS we already computed above — no extra RMS math on
            # the audio path. Kept inside this same try/except so a
            # bad chunk degrades the meter, never the recording.
            self._mic_level_ema = (
                DUCK_SMOOTHING * rms
                + (1.0 - DUCK_SMOOTHING) * self._mic_level_ema
            )
        except Exception:
            # Don't let RMS math kill the audio path
            pass
        # Live transcription path. We do this OUTSIDE the chunks_lock
        # because resampling is CPU work and we don't want to delay the
        # disk-writer thread waiting on it. push_audio is internally
        # thread-safe via its own buffer lock.
        live = self._live_transcriber
        if live is not None and live.is_running:
            try:
                # Mic duck: if far-end audio is loud right now, the
                # user's mic is bleeding speaker output and the live
                # "You" transcript would pollute with echo of what
                # the "Them" transcript already captures cleanly.
                # Attenuate before pushing. "Right now" needs a recent
                # chunk as well as a loud one: Windows stops delivering
                # the moment nothing plays, and the level then stayed at
                # whatever the last word was, ducking the user's own
                # voice until the far end spoke again.
                last = self._last_loopback_chunk_at
                far_end_loud = (
                    self._loopback_level_ema > DUCK_LEVEL_THRESHOLD
                    and last is not None
                    and (self._now() - last).total_seconds()
                    < DUCK_STALE_S)
                if far_end_loud:
                    mic_for_live = mono * DUCK_ATTENUATION
                else:
                    mic_for_live = mono
                live.push_audio(self._live_mic_resampler.convert(
                    mic_for_live, self._capture_sr, LIVE_SR))
            except Exception as e:
                # Never let live transcription kill the recording. A
                # bad chunk just means a glitch in the live preview.
                logger.debug(f"Live push_audio failed: {e}")

    def _on_loopback_chunk(self, chunk: np.ndarray) -> None:
        """Loopback (system audio) chunks routed into the live
        transcriber. Same resample-to-16k step as mic. AudioCapture's
        loopback sample rate is on the capture instance once start()
        runs; we read it lazily here because at __init__ time the
        capture hasn't opened the loopback stream yet."""
        if not self._recording:
            return
        mono = chunk.mean(axis=1) if chunk.ndim > 1 else chunk
        if not len(mono):
            return
        # Capture-confidence bookkeeping: this chunk arrived at all,
        # regardless of its level — mirrors _last_chunk_at on the mic
        # side. Outside the try/except below so a downstream RMS bug
        # can never make the system stream look "dead" when it isn't.
        self._last_loopback_chunk_at = self._now()
        if not np.isfinite(mono).all():
            # A running average never recovers from a NaN: the meter read
            # zero and the mic was never ducked again.
            return
        try:
            # Update the rolling level estimate that the mic-duck gate
            # in _on_audio_chunk reads. RMS over the chunk smoothed with
            # an exponential moving average so brief silences within
            # speech don't release the gate.
            chunk_rms = float(np.sqrt(np.mean(mono.astype(np.float32) ** 2)))
            self._loopback_level_ema = (
                DUCK_SMOOTHING * chunk_rms
                + (1.0 - DUCK_SMOOTHING) * self._loopback_level_ema
            )
            # Dead-air watchdog: far-end audio counts as "the room is
            # alive". Without this, muting your own mic during a meeting
            # makes the silence timer run even though the other people
            # are still talking — the recorder would auto-stop mid-call.
            # This runs whether or not live transcription is enabled.
            #
            # Loopback uses DUCK_LEVEL_THRESHOLD (not SILENCE_RMS_FLOOR
            # like the mic does) because the system audio stream
            # typically carries low-level codec hiss / keepalive noise
            # even after the meeting ends. The lower mic floor is right
            # for whispered speech; the higher loopback floor only
            # counts actual far-end speech. Same floor used by
            # _stream_state() to decide flowing vs. silent for the
            # system-audio meter.
            if chunk_rms > DUCK_LEVEL_THRESHOLD:
                now = self._now()
                self._last_speech_at = now
                self._last_loopback_audio_at = now
        except Exception:
            # Never let RMS math kill the audio path.
            pass

        # Live-transcription tee. Independent of the watchdog update
        # above so disabling the live preview doesn't re-introduce the
        # mute-triggers-auto-stop bug.
        live = self._live_transcriber
        if live is None or not live.is_running:
            return
        capture = self._capture
        if capture is None:
            return
        loopback_sr = capture.loopback_sr or LIVE_SR
        try:
            live.push_loopback(self._live_loopback_resampler.convert(
                mono, loopback_sr, LIVE_SR))
        except Exception as e:
            logger.debug(f"Live push_loopback failed: {e}")

    def _on_loopback_gap(self, samples: int) -> None:
        """System audio was silent for ``samples`` without delivering
        anything. Keeps the live transcript's far-end clock right."""
        live = self._live_transcriber
        capture = self._capture
        if not self._recording or live is None or capture is None:
            return
        try:
            live.skip_loopback(self._live_loopback_resampler.skip(
                samples, capture.loopback_sr or LIVE_SR, LIVE_SR))
        except Exception as e:
            logger.debug(f"Live skip_loopback failed: {e}")

    def _start_session_log(self, session_id: str) -> None:
        try:
            # The session log writes to a LOCAL-only temp dir during the
            # capture, then gets copied to recordings_dir on stop. v2.10.5
            # moved the WAV temps off cloud-synced recordings_dir to fix
            # the catastrophic drift bug; we missed this FileHandler.
            #
            # The handler is attached to the ROOT logger at DEBUG level,
            # so every logger.info / logger.debug from ANY thread —
            # including the sounddevice audio-capture callback — writes
            # synchronously through this handler. When recordings_dir is
            # on OneDrive / Google Drive / iCloud, each write blocks on
            # the cloud sync driver (50–500 ms vs ~50 μs to local NTFS).
            # The audio ring buffer overflows under the resulting micro-
            # stalls and samples are dropped on whichever capture thread
            # logged. Field repro on 2.10.5: 55-min Demo Discussion
            # Emily session, mic↔loopback drift ~1215 s (≈22 s per min)
            # — the WAVs were on local temp, but the session log was
            # still on G:\My Drive\Recordings\.
            #
            # Capture path goes to %TEMP%\meeting_recorder_capture\ ;
            # _stop_session_log copies the finished log to
            # recordings_dir as a one-shot write that the cloud sync can
            # absorb without contention.
            capture_dir = _local_capture_dir()
            self._session_log_temp = str(
                capture_dir / f"session_{session_id}.log")
            self._session_log_final = str(
                Path(self._settings.recordings_dir).resolve()
                / f"session_{session_id}.log")
            handler = logging.FileHandler(
                self._session_log_temp, encoding="utf-8")
            handler.setLevel(logging.DEBUG)
            handler.setFormatter(logging.Formatter(SESSION_LOG_FMT))
            logging.getLogger().addHandler(handler)
            self._session_log_handler = handler
            logger.info(
                f"Session log started: {self._session_log_temp} "
                f"(will copy to {self._session_log_final} on stop)")
        except Exception as e:
            logger.warning(f"Could not create session log file: {e}")

    def _clear_if_still_ours(self, field: str, value: Any) -> None:
        """Set ``self.<field>`` to None only if it still holds ``value``.

        A stop that finishes while the next meeting is already recording
        must leave that meeting's state alone. Identity for objects,
        equality for paths — both are what "still ours" means here.
        """
        current = getattr(self, field, None)
        if current is None or value is None:
            return
        if current is value or current == value:
            setattr(self, field, None)

    def _stop_session_log(self, own: "Optional[_RecordingHandles]" = None) -> None:
        """Close and copy out ONE recording's session log.

        ``own`` is the stopping recording's snapshot. Reading the handler
        from ``self`` instead is how, on 2026-09-15, meeting A's stop
        closed meeting C's log 28 minutes early — and left A's own
        handler attached to the root logger, writing every later line of
        every later meeting into A's file.
        """
        if own is None:
            handler = self._session_log_handler
            src = getattr(self, "_session_log_temp", None)
            dst = getattr(self, "_session_log_final", None)
        else:
            handler, src, dst = own.log_handler, own.log_temp, own.log_final
        if handler:
            logger.info("Session log closed.")
            logging.getLogger().removeHandler(handler)
            handler.close()
            self._clear_if_still_ours("_session_log_handler", handler)
            # Copy the local-only temp log into recordings_dir so it
            # rides cloud sync alongside the WAV and JSON. One-shot
            # copy, no contention with an active capture thread.
            if src and dst:
                try:
                    Path(dst).parent.mkdir(parents=True, exist_ok=True)
                    import shutil
                    shutil.copy2(src, dst)
                    try:
                        Path(src).unlink()
                    except OSError:
                        pass
                    logger.info(f"Session log copied to {dst}")
                except Exception as e:
                    # Non-fatal — the log still exists in the temp dir
                    # for local debugging; user-visible session content
                    # (WAV, JSON) is unaffected.
                    logger.warning(
                        f"Could not copy session log to {dst}: {e}")
            # Only if these are still THIS recording's paths — a meeting
            # that started during the stop owns them now.
            self._clear_if_still_ours("_session_log_temp", src)
            self._clear_if_still_ours("_session_log_final", dst)

    def _build_audio_path(self, session_id: str) -> str:
        recordings_dir = Path(self._settings.recordings_dir)
        recordings_dir.mkdir(parents=True, exist_ok=True)
        return str(recordings_dir / f"session_{session_id}.wav")

    def _build_session_json_path(self, session_id: str) -> Path:
        recordings_dir = Path(self._settings.recordings_dir)
        recordings_dir.mkdir(parents=True, exist_ok=True)
        return recordings_dir / f"session_{session_id}.json"

    def _write_session_stub(self, session: "Session") -> None:
        """Atomically write the session's current state to its session
        JSON.

        SURVIVES-CRASH DESIGN (v2.11.1, field repro 2026-06-15): historically
        the session JSON was only written AFTER ``finalize_recording_streaming``
        completed in ``stop_recording``. A native segfault in scipy /
        libsndfile during finalize (the 8B88C1C3 case) killed the backend
        before the JSON was ever written — the meeting silently vanished
        from the Sessions list as if it had never been recorded, even
        though the temp WAVs were sitting on disk.

        We now write the JSON early:

        1. On ``start_recording`` — minimal stub with ``session_id``,
           ``started_at``, the planned ``audio_path``, and the name,
           client and invite. ``ended_at`` stays ``None``. If anything
           crashes mid-recording the user still sees a "Recording in progress (recovery available)"
           row pointing at the right temp WAVs.
        2. On ``stop_recording`` — re-saved with ``ended_at``,
           ``audio_actual_duration_s``, sync-integrity fields, etc.
           AFTER finalize completes. If finalize itself segfaults the
           stub from step 1 stays on disk.

        Uses the same atomic temp-file + rename pattern as SessionService
        (a half-written JSON would be worse than no JSON). Failures are
        logged but not raised — capture must not be blocked by a JSON-
        write hiccup."""
        try:
            json_path = self._build_session_json_path(session.session_id)
            data = json.dumps(session.to_dict(), indent=2, ensure_ascii=False)
            fd, tmp_path = tempfile.mkstemp(
                dir=json_path.parent, suffix=".json.tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(data)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                replace_with_retry(tmp_path, json_path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception as e:
            logger.warning(
                f"Could not write session stub for "
                f"{session.session_id}: {e}")

    @staticmethod
    def _run_finalize_subprocess(
        mic_wav_path: str,
        loopback_wav_path: Optional[str],
        output_wav_path: str,
        target_sr: int,
        loopback_start_offset_s: Optional[float],
        echo_cancellation_enabled: bool = False,
        channel_attribution_enabled: bool = False,
        conference_room_mode: bool = False,
    ) -> tuple[float, bool, Optional[dict]]:
        """Merge in a child process, so a native crash in the merge
        cannot take the backend down. See utils/finalize_runner.py."""
        return run_finalize_subprocess(
            mic_wav_path=mic_wav_path,
            loopback_wav_path=loopback_wav_path,
            output_wav_path=output_wav_path,
            target_sr=target_sr,
            loopback_start_offset_s=loopback_start_offset_s,
            echo_cancellation_enabled=echo_cancellation_enabled,
            channel_attribution_enabled=channel_attribution_enabled,
            conference_room_mode=conference_room_mode,
        )
