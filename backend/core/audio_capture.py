"""
Audio capture: mic + system audio (loopback).

Two platform implementations behind one interface:

- Windows: WASAPI loopback via pyaudiowpatch. The user's chosen system
  audio device is opened as an "input" by the WASAPI loopback feature,
  which gives a real-time copy of whatever the OS is playing.

- macOS: requires the user to install BlackHole (`brew install blackhole-2ch`)
  or another virtual loopback driver. The OS has no first-party loopback
  API for non-screen-recording contexts, so we list any input device whose
  name suggests it's a loopback (BlackHole / Loopback / Soundflower /
  AggregateDevice) and open it as an ordinary sounddevice InputStream.
  No pyaudiowpatch dependency on this path.

Linux is untested but should follow the macOS path through PulseAudio /
PipeWire (loopback exposed as a normal capture source).
"""

import contextlib
import os
import queue as _queue
import sys
import threading
import time
from typing import Callable, List, Optional
import numpy as np
import sounddevice as sd

from core.mic_open_plan import build_mic_open_plan
from utils.logger import get_logger

logger = get_logger(__name__)

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"

# pyaudiowpatch is Windows-only; importing it on Mac/Linux will ImportError.
# We swallow that and switch to the sounddevice-based loopback path.
pyaudio = None  # type: ignore
if IS_WINDOWS:
    try:
        import pyaudiowpatch as _pyaudio  # type: ignore
        pyaudio = _pyaudio
    except ImportError as e:
        logger.warning(f"pyaudiowpatch not available on Windows: {e}. "
                       "System audio loopback will be unavailable.")

# PORTAUDIO IS PROCESS-GLOBAL AND NOT THREAD-SAFE.
#
# `PyAudio()` calls `Pa_Initialize()` and `.terminate()` calls
# `Pa_Terminate()`. Those maintain a single process-wide refcount and
# device list in C, and PortAudio's own documentation is explicit that
# they must not be called concurrently. Two threads inside them at the
# same moment corrupt the heap — and because it is a C-level corruption
# there is no Python exception to catch: the interpreter is killed
# outright.
#
# FIELD CRASH 2026-08-20, and it was an unrecoverable boot loop.
# faulthandler caught two threads inside pyaudiowpatch simultaneously:
#
#   Thread A  _prewarm_audio → list_output_devices → PyAudio.terminate()
#   Thread B  auto-record starting a recording → PyAudio.__init__()
#
#   Windows fatal exception: access violation   (0xC0000005)
#   ...and on other spawns 0xC0000374, heap corruption — the same fault
#   surfacing at a different allocation.
#
# What made it fatal rather than occasional: the user had a meeting
# already IN PROGRESS, so `AutoRecordService` fired a recording start
# within milliseconds of startup — exactly when `_prewarm_audio` runs.
# The backend died, the supervisor respawned it, the meeting was still
# in progress, and it died again. Sixteen crash-respawn cycles in four
# minutes, with the app unusable throughout and no way to reach Settings
# to turn auto-record off.
#
# One lock, held across the whole init → use → terminate span, is the
# only correct fix: a lock around init alone still permits one thread to
# terminate while another is enumerating.
#
# It is deliberately module-global rather than per-instance — the
# resource being guarded is the PortAudio library itself, not any one
# PyAudio object, so per-instance locking would guard nothing.
_PORTAUDIO_LOCK = threading.RLock()


def portaudio_new():
    """Construct a PyAudio handle with `Pa_Initialize()` serialised.

    For the LONG-LIVED handle a recording owns: it must outlive the
    call, so it cannot use `portaudio_session` below. Pair it with
    `portaudio_terminate`.

    The lock is held only across construction, never for the length of
    a recording — holding it that long would block every device
    enumeration in the app for the whole call, which is a hang rather
    than a fix.
    """
    if pyaudio is None:
        raise RuntimeError("pyaudiowpatch is not available on this platform")
    with _PORTAUDIO_LOCK:
        return pyaudio.PyAudio()


def portaudio_terminate(p) -> None:
    """Terminate a handle from `portaudio_new` with `Pa_Terminate()`
    serialised against every other PortAudio entry point.

    Never raises: teardown runs on stop and error paths where a throw
    would mask the original failure.
    """
    if p is None:
        return
    try:
        with _PORTAUDIO_LOCK:
            p.terminate()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"PortAudio terminate failed: {e}")


@contextlib.contextmanager
def portaudio_session():
    """Yield a PyAudio handle, exclusively, and always terminate it.

    Every `PyAudio()` / `.terminate()` pair in this module goes through
    here. Callers must not hold the handle beyond the `with` block —
    the guarantee is that no other thread is inside PortAudio for its
    duration, and that ends when the block does.

    Reentrant (`RLock`) because the capture path can legitimately
    re-enter while already holding it (a device enumeration during
    stream setup); a plain `Lock` would deadlock that instead of
    crashing, which is not an improvement.
    """
    if pyaudio is None:
        raise RuntimeError("pyaudiowpatch is not available on this platform")
    # The lock is held across the WHOLE span, not just construction:
    # guarding init alone still permits another thread to terminate
    # while this one is enumerating, which is the same crash.
    with _PORTAUDIO_LOCK:
        p = pyaudio.PyAudio()
        try:
            yield p
        finally:
            try:
                p.terminate()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"PortAudio terminate failed: {e}")


SAMPLE_RATE = 16000
BLOCK_SIZE = 1024

# sd.query_devices() can take 1-3s on systems with a lot of audio hardware
# (Bluetooth stack enumeration is expensive). Cache the friendly list for
# a minute so UI refreshes are instant and we don't pay that cost repeatedly.
_DEVICE_CACHE_LOCK = threading.Lock()
_DEVICE_CACHE_TTL = 60
_input_cache: Optional[tuple[float, List[dict]]] = None
_output_cache: Optional[tuple[float, List[dict]]] = None

# Substrings that identify virtual loopback devices on macOS. The user
# installs at least one of these (BlackHole is the recommended free
# option) and picks it from the System Audio dropdown to capture audio
# the other meeting participants are playing.
_MAC_LOOPBACK_NAME_HINTS = (
    "blackhole",
    "loopback",
    "soundflower",
    "vb-cable",
    "aggregate",   # user-created Aggregate Device
    "multi-output", # not technically input but shows what user routed
)


# ── Picking up devices connected after launch ────────────────────────
#
# PortAudio takes its device list once, when it is initialised, and
# sounddevice initialises it once, at import. A Bluetooth headset
# connected after the app started was therefore invisible — to the mic
# list and to recording — until the whole app was restarted (field
# report 2026-09-23, macOS). The 60 s cache above was a second, smaller
# layer of the same staleness.
#
# refresh_devices() re-initialises sounddevice's PortAudio so the next
# enumeration sees the hardware as it is now. Terminating PortAudio with
# a stream open is undefined behaviour, so it only runs when no capture
# holds a stream: every AudioCapture registers itself here, under
# _PORTAUDIO_LOCK, BEFORE it opens anything, and leaves only once every
# stream it opened has closed. A capture whose close timed out stays
# registered — an abandoned stream may still be live, and a restart is a
# better outcome than a crash.
_ACTIVE_CAPTURES: set = set()

# Native macOS system audio is watched and reopened when it stops
# delivering — see core/system_audio_watch.py for the rule and the
# field data behind it. Module-level so a test can shorten them.
from core.system_audio_watch import (  # noqa: E402
    RETRY_DELAYS_S as NATIVE_RETRY_DELAYS_S,
    STALL_AFTER_S as NATIVE_STALL_AFTER_S,
)
#: How often the watch looks; a stop reported by macOS wakes it at once.
NATIVE_WATCH_INTERVAL_S = 1.0


def _register_capture(capture: object) -> None:
    with _PORTAUDIO_LOCK:
        _ACTIVE_CAPTURES.add(id(capture))


def _unregister_capture(capture: object) -> None:
    with _PORTAUDIO_LOCK:
        _ACTIVE_CAPTURES.discard(id(capture))


def _reinitialize_portaudio() -> None:
    """sounddevice's documented way to see newly connected devices."""
    sd._terminate()
    sd._initialize()


def refresh_devices() -> bool:
    """Re-scan audio hardware. True when the next listing will reflect
    devices connected since launch; False when a capture is open and the
    re-scan was skipped (the caller still gets the current list)."""
    global _input_cache, _output_cache
    with _PORTAUDIO_LOCK:
        if _ACTIVE_CAPTURES:
            logger.info("Device re-scan skipped: a capture stream is open")
            return False
        try:
            _reinitialize_portaudio()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Device re-scan failed: {e}")
            return False
        with _DEVICE_CACHE_LOCK:
            _input_cache = None
            _output_cache = None
    logger.info("Audio devices re-scanned")
    return True


def _query_devices() -> list:
    """The device list, never while a re-scan has PortAudio torn down:
    asking then fails, or crashes the process inside the driver. (Inside
    a capture this is not needed: a re-scan refuses to run then.)"""
    with _PORTAUDIO_LOCK:
        return list(sd.query_devices())


def _write_silence(writer, samples: int, chunk: int = SAMPLE_RATE * 10) -> None:
    """Write ``samples`` of silence in bounded pieces."""
    remaining = int(samples)
    while remaining > 0:
        n = min(remaining, chunk)
        writer.write(np.zeros(n, dtype=np.float32))
        remaining -= n


def _get_wasapi_host_api_index() -> Optional[int]:
    """Find the Windows WASAPI host API index for sounddevice deduplication."""
    try:
        for i, api in enumerate(sd.query_hostapis()):
            if "WASAPI" in api.get("name", ""):
                return i
    except Exception as e:
        # Returning None silently disables WASAPI device dedup, so the
        # device list gets duplicates and the user picks a phantom.
        # Say why rather than leaving that unexplained.
        logger.debug("WASAPI host-api lookup failed: %s", e)
    return None


def _clean_device_name(raw: str) -> Optional[str]:
    """
    Normalize and filter device names. Returns None for junk entries we
    never want to show (raw Windows registry paths, empty names, etc.).
    """
    if not raw:
        return None
    name = raw.strip()
    if not name:
        return None
    # WDM-KS entries look like: "Input (@System32\drivers\bthhfenum.sys,#2;%1 Hands-Free%0 ;(Jabra Elite 85t))"
    # These are raw PnP path strings — friendly names live in WASAPI/MME.
    if "@System32\\" in name or "@system32\\" in name:
        return None
    if name.startswith("Input (") and "\\" in name:
        return None
    if name.startswith("Output (") and "\\" in name:
        return None
    if name in ("Input ()", "Output ()"):
        return None
    return name


def list_input_devices() -> List[dict]:
    """
    One clean entry per physical mic. Cached for 60s.

    Windows: dedupes across WASAPI/MME/DirectSound, prefers WASAPI.
    macOS: walks Core Audio host devices and skips loopback drivers
    (those go in list_output_devices instead so the UI distinguishes
    "what mic captures me" from "what captures the other side").
    """
    global _input_cache
    with _DEVICE_CACHE_LOCK:
        if _input_cache is not None:
            ts, val = _input_cache
            if time.time() - ts < _DEVICE_CACHE_TTL:
                return val

    try:
        hostapis = sd.query_hostapis()
    except Exception:
        hostapis = []

    if IS_WINDOWS:
        ALLOWED_APIS = ("WASAPI", "MME", "DirectSound")

        def api_rank(api_name: str) -> int:
            if "WASAPI" in api_name: return 0
            if "MME" in api_name: return 1
            if "DirectSound" in api_name: return 2
            return 99

        # Keep the best-ranked entry per cleaned device name
        best: dict[str, tuple[int, int, dict]] = {}
        for idx, dev in enumerate(_query_devices()):
            if dev.get("max_input_channels", 0) <= 0:
                continue
            api_idx = dev.get("hostapi", -1)
            api_name = hostapis[api_idx].get("name", "") if 0 <= api_idx < len(hostapis) else ""
            if not any(tag in api_name for tag in ALLOWED_APIS):
                continue
            clean = _clean_device_name(dev.get("name", ""))
            if not clean:
                continue
            rank = api_rank(api_name)
            if clean not in best or rank < best[clean][0]:
                best[clean] = (rank, idx, dev)

        devices = [
            {
                "index": idx,
                "name": name,
                "max_input_channels": dev["max_input_channels"],
                "default_samplerate": dev["default_samplerate"],
            }
            for name, (_, idx, dev) in best.items()
        ]
    else:
        # macOS / Linux: Core Audio (Mac) or ALSA/PulseAudio (Linux) names
        # are already user-friendly. Skip loopback drivers — those go in
        # the System Audio dropdown so we don't show BlackHole twice.
        devices = []
        seen = set()
        for idx, dev in enumerate(_query_devices()):
            if dev.get("max_input_channels", 0) <= 0:
                continue
            name = (dev.get("name") or "").strip()
            if not name:
                continue
            low = name.lower()
            if any(hint in low for hint in _MAC_LOOPBACK_NAME_HINTS):
                continue
            if name in seen:
                continue
            seen.add(name)
            devices.append({
                "index": idx,
                "name": name,
                "max_input_channels": dev["max_input_channels"],
                "default_samplerate": dev["default_samplerate"],
            })

    devices.sort(key=lambda d: d["name"].lower())
    with _DEVICE_CACHE_LOCK:
        _input_cache = (time.time(), devices)
    return devices


def invalidate_device_cache():
    global _input_cache, _output_cache
    with _DEVICE_CACHE_LOCK:
        _input_cache = None
        _output_cache = None
    # A device-list change (unplug/replug, default-device switch) can
    # also stale-out core.audio_format_inspector's per-device mix-
    # format cache — a cached "no match" for a renamed/removed device
    # should not outlive the device list that produced it. Deferred
    # import: keeps this cross-platform module from taking a hard
    # import-time dependency on the Windows-only pycaw inspector.
    try:
        from core.audio_format_inspector import invalidate_mix_format_cache
        invalidate_mix_format_cache()
    except Exception as e:
        # Windows-only dependency, so absence is normal and not worth a
        # warning — but a FAILURE here leaves a stale mix-format cache,
        # which shows up later as an open at the wrong sample rate.
        logger.debug("mix-format cache not invalidated: %s", e)


def _find_device_alternatives(primary_idx: int) -> List[int]:
    """
    Given a device index, return other indices that refer to the SAME
    physical device via other host APIs — MME / DirectSound / WDM-KS —
    ranked from most-to-least compatible. Used as fallbacks when the
    primary (WASAPI) entry refuses to open. Windows-only behaviour;
    on macOS / Linux every device only appears under one host API so
    this returns [].
    """
    if not IS_WINDOWS:
        return []
    try:
        with _PORTAUDIO_LOCK:
            hostapis = sd.query_hostapis()
            primary = sd.query_devices(primary_idx)
    except Exception:
        return []
    name = primary.get("name", "")
    if not name:
        return []

    def api_rank(api_name: str) -> int:
        if "MME" in api_name: return 0
        if "DirectSound" in api_name: return 1
        if "WASAPI" in api_name: return 2
        if "WDM-KS" in api_name: return 3
        return 4

    alternatives = []
    for idx, dev in enumerate(_query_devices()):
        if idx == primary_idx:
            continue
        if dev.get("max_input_channels", 0) <= 0:
            continue
        if dev.get("name") != name:
            continue
        api_idx = dev.get("hostapi", -1)
        api_name = ""
        if 0 <= api_idx < len(hostapis):
            api_name = hostapis[api_idx].get("name", "") or ""
        alternatives.append((api_rank(api_name), idx))
    alternatives.sort(key=lambda x: x[0])
    return [idx for _, idx in alternatives]


def fallback_output_device() -> Optional[dict]:
    """What to record system audio from when the chosen output is gone:
    whatever the computer is playing through now, which after a headset
    is unplugged is where the meeting went. None when that cannot be
    told; a guess would record the wrong thing and look right."""
    if IS_WINDOWS and pyaudio is not None:
        try:
            with portaudio_session() as p:
                dev = p.get_default_wasapi_loopback()
            return {"index": int(dev["index"]), "name": str(dev["name"])}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"No default speaker to fall back to: {e}")
            return None
    from core import mac_system_audio
    if mac_system_audio.is_supported():
        return {"index": mac_system_audio.SYSTEM_AUDIO_INDEX,
                "name": mac_system_audio.SYSTEM_AUDIO_NAME}
    return None


def list_output_devices() -> List[dict]:
    """
    List loopback / system-audio devices. Cached.

    Windows: WASAPI loopback via pyaudiowpatch — every output device
    auto-exposes a loopback "input" with `isLoopbackDevice` = True.

    macOS / Linux: enumerate sounddevice inputs whose name suggests they
    are virtual loopback drivers (BlackHole etc.). The user must install
    one — see MAC_SETUP.md. If none are present the list is empty and
    the UI degrades to mic-only capture.
    """
    global _output_cache
    with _DEVICE_CACHE_LOCK:
        if _output_cache is not None:
            ts, val = _output_cache
            if time.time() - ts < _DEVICE_CACHE_TTL:
                return val

    devices: list[dict] = []

    if IS_WINDOWS and pyaudio is not None:
        try:
            # Under portaudio_session, so a recording starting on
            # another thread cannot be inside Pa_Initialize() while this
            # enumeration is inside Pa_Terminate(). That exact pair
            # crash-looped the backend on 2026-08-20 — see the comment
            # on _PORTAUDIO_LOCK. The terminate that used to sit at the
            # end of this block is now the context manager's, so an
            # exception mid-enumeration also releases PortAudio instead
            # of leaking an initialised library.
            with portaudio_session() as p:
                wasapi_info = None
                for i in range(p.get_host_api_count()):
                    api = p.get_host_api_info_by_index(i)
                    if api["name"] == "Windows WASAPI":
                        wasapi_info = api
                        break

                if wasapi_info:
                    for i in range(wasapi_info["deviceCount"]):
                        dev = p.get_device_info_by_host_api_device_index(
                            wasapi_info["index"], i)
                        if dev.get("isLoopbackDevice", False):
                            devices.append({
                                "index": dev["index"],
                                "name": dev["name"],
                                "channels": int(dev["maxInputChannels"]),
                                "default_samplerate": dev["defaultSampleRate"],
                            })
        except Exception as e:
            logger.warning(f"Could not enumerate loopback devices: {e}")
    else:
        # macOS 13+: native system audio (ScreenCaptureKit) comes first —
        # it records whatever the Mac plays through ANY output, Bluetooth
        # included, with no BlackHole and no Multi-Output Device. See
        # core/mac_system_audio.py. Virtual loopback drivers stay listed
        # below for older macOS and for anyone who prefers them.
        from core import mac_system_audio
        if mac_system_audio.is_supported():
            devices.append({
                "index": mac_system_audio.SYSTEM_AUDIO_INDEX,
                "name": mac_system_audio.SYSTEM_AUDIO_NAME,
                "channels": mac_system_audio.CHANNELS,
                "default_samplerate": mac_system_audio.SAMPLE_RATE,
            })
        # macOS / Linux: list any input device whose name matches a known
        # virtual-loopback driver. We use sounddevice indices directly so
        # AudioCapture can open them as ordinary InputStreams below.
        try:
            for idx, dev in enumerate(_query_devices()):
                if dev.get("max_input_channels", 0) <= 0:
                    continue
                name = (dev.get("name") or "").strip()
                if not name:
                    continue
                low = name.lower()
                if not any(hint in low for hint in _MAC_LOOPBACK_NAME_HINTS):
                    continue
                devices.append({
                    "index": idx,
                    "name": name,
                    "channels": int(dev["max_input_channels"]),
                    "default_samplerate": dev["default_samplerate"],
                })
        except Exception as e:
            logger.warning(f"Could not enumerate loopback devices: {e}")

    with _DEVICE_CACHE_LOCK:
        _output_cache = (time.time(), devices)
    return devices


def probe_mic_device(mic_idx: int) -> dict:
    """Open the selected microphone, close it again, and report.

    The only way to know a device opens is to open it. Everything the
    Record tab called "Ready to record" before this was the fact that a
    device was SELECTED — see core/mic_probe for the field report where
    that green light sat over a mic that could not record at all.

    Runs the SAME ladder Start Recording runs (build_mic_open_plan), so
    what this proves is what recording will actually attempt. A probe
    with its own ladder would be worse than none: it would be
    confidently wrong.

    The stream is closed immediately. Callers must guarantee no
    recording is in progress — every PortAudio entry point in this
    process is serialised for the 2026-08-20 access-violation, and a
    probe is not worth any part of that risk.
    """
    from core.mic_probe import summarize_probe

    candidates = []
    for dev_idx in [mic_idx] + _find_device_alternatives(mic_idx):
        try:
            candidates.append((dev_idx, sd.query_devices(dev_idx)))
        except Exception as e:
            logger.debug(f"probe: cannot query device [{dev_idx}]: {e}")

    plan = build_mic_open_plan(candidates)
    opened = None
    last_err = None
    tried = 0

    with _PORTAUDIO_LOCK:
        for attempt in plan:
            tried += 1
            stream = None
            try:
                stream = sd.InputStream(
                    device=attempt["device"],
                    channels=attempt["channels"],
                    samplerate=attempt["samplerate"],
                    blocksize=attempt["blocksize"],
                    latency=attempt["latency"],
                    dtype="float32",
                )
                # Opening alone can succeed on a device that fails to
                # START — the field log shows exactly that distinction
                # ("Error opening" vs "Error starting"). Probing only
                # the open would hand back a green light for a device
                # that still cannot record.
                stream.start()
                stream.stop()
                opened = attempt
                break
            except Exception as e:
                last_err = e
            finally:
                if stream is not None:
                    try:
                        stream.close()
                    except Exception as ce:
                        logger.debug(f"probe: closing candidate: {ce}")

    if opened:
        logger.info(
            f"Mic probe OK: device=[{opened['device']}] "
            f"ch={opened['channels']} sr={opened['samplerate']} "
            f"after {tried}/{len(plan)} attempt(s)")
    else:
        logger.warning(
            f"Mic probe failed after {tried}/{len(plan)} attempt(s): "
            f"{last_err}")

    return summarize_probe(
        opened=opened,
        attempts_tried=tried,
        total_attempts=len(plan),
        selected_device=mic_idx,
        error=str(last_err) if last_err is not None else None,
    ).as_dict()


class AudioCapture:

    def __init__(
        self,
        mic_device_index: Optional[int],
        output_device_index: Optional[int],
        on_chunk: Callable[[np.ndarray], None],
        loopback_wav_path: Optional[str] = None,
        on_loopback_chunk: Optional[Callable[[np.ndarray], None]] = None,
        on_loopback_gap: Optional[Callable[[int], None]] = None,
    ):
        self._mic_idx = mic_device_index
        self._out_idx = output_device_index
        self._on_chunk = on_chunk
        # Optional second callback that fires for every loopback (system
        # audio) chunk in addition to the WAV writer. Used by live
        # transcription to mix mic + loopback in real time so the user
        # sees what other meeting participants are saying as they say it.
        # The callback runs on the loopback reader thread (Win) or the
        # writer thread (Mac); recording_service routes it onward to
        # LiveTranscriber.push_loopback. None = WAV-only behaviour
        # (matches v1 — no live transcription consumer).
        self._on_loopback_chunk = on_loopback_chunk
        # Fires, on the same thread, just before a chunk that follows a
        # silence the stream did not deliver, with that silence's length
        # in samples. The WAV gets the silence written; a consumer that
        # keeps its own clock has to be told.
        self._on_loopback_gap = on_loopback_gap
        self._streams: List[sd.InputStream] = []
        self._lock = threading.Lock()
        self._running = False
        self._chunk_count = 0
        self.actual_sr = SAMPLE_RATE
        # Windows-only PyAudio handle; unused on Mac (we use sounddevice
        # for both mic and loopback there).
        self._pa = None
        self._pa_stream = None
        self._loopback_wav_path = loopback_wav_path
        self._loopback_writer: Optional[object] = None
        # macOS path uses a sounddevice InputStream for loopback. Tracked
        # separately from the mic stream so we can stop them independently.
        self._loopback_sd_stream: Optional[sd.InputStream] = None
        self._loopback_thread: Optional[threading.Thread] = None
        self._loopback_sr: int = SAMPLE_RATE
        self._loopback_channels: int = 1
        # WHY system audio did not open, when it did not. Read by
        # RecordingService.get_capture_levels so the user is told at once,
        # in terms of the cause — before this, the failure existed only as
        # a WARNING log line, and the UI waited 45 s of "silence" and then
        # suggested a restart that re-opens the same device the same way
        # (field report 2026-09-15). None = opened, or never configured.
        self.loopback_error: Optional[str] = None
        # core.mac_system_audio.ScreenCaptureAudio when system audio is
        # recorded natively on macOS (no BlackHole).
        self._native_loopback = None
        # The native stream is watched and reopened when it stops
        # delivering (core/system_audio_watch.py). _native_gen names the
        # stream currently trusted, so a replaced stream that still
        # delivers is not written beside its replacement; _native_lock
        # orders a reopen against stop().
        self._native_gen: int = 0
        self._native_lock = threading.Lock()
        self._native_wake = threading.Event()
        self._native_watch_thread: Optional[threading.Thread] = None
        self._open_native_loopback = None
        self._loopback_watch = None
        # Wallclock anchors stamped on the FIRST chunk that actually arrives
        # from each stream. WASAPI loopback typically starts a few hundred ms
        # after the mic stream because it blocks until audio plays — without
        # these, the merge step right-aligns by sample count, which assumes
        # both streams stopped at the same instant (close enough at stop, but
        # leaves the START offset wrong). recording_service.py reads these
        # and passes a known offset to finalize_recording_streaming so the
        # mix uses true cross-stream timing instead of a heuristic.
        self.mic_start_monotonic: Optional[float] = None
        self.loopback_start_monotonic: Optional[float] = None
        # Read-only capture telemetry for the sync-integrity check at stop.
        # We count samples actually delivered per stream and how many times
        # the driver flagged an overflow (frames dropped before the
        # callback ran). Comparing delivered-samples to wall-clock-elapsed
        # tells us if a stream fell behind real time (dropped frames /
        # clock drift) — the data the dev's "measure first" plan needs,
        # without touching the audio write path.
        self._mic_samples: int = 0
        self._loopback_samples: int = 0
        self._mic_overflows: int = 0
        self._loopback_overflows: int = 0
        # Loopback blocks that reached no file because the writer fell
        # behind and the queue was full. Silence of the same length is
        # written in their place (_shed_samples), so what follows stays
        # where it was said.
        self._loopback_drops: int = 0
        # Audio on its way to the loopback writer thread. Bounded, so a
        # disk that stalls cannot take the memory with it. An ``int`` item
        # is that many samples of silence; None ends the file.
        self._loopback_queue = _queue.Queue(maxsize=1024)
        # When the system-audio stream ended by itself on a path that has
        # no watch to reopen it (Windows).
        self._loopback_ended_at: Optional[float] = None

    def get_capture_stats(self) -> dict:
        """Per-stream sample counts + overflow counts + sample rates.
        Read at stop_recording to compute sync-integrity metrics. Pure
        read of counters incremented in the callbacks — no side effects."""
        from core.system_audio_watch import reason_token
        watch = getattr(self, "_loopback_watch", None)
        return {
            "mic_samples": self._mic_samples,
            "loopback_samples": self._loopback_samples,
            "mic_overflows": self._mic_overflows,
            "loopback_overflows": self._loopback_overflows,
            "loopback_drops": getattr(self, "_loopback_drops", 0),
            # Silence inserted where system audio paused (nothing
            # playing) — counted in loopback_samples, reported apart.
            "loopback_gap_filled_s": round(
                getattr(getattr(self, "_loopback_gaps", None),
                        "padded_seconds", 0.0), 3),
            # The native macOS stream stopped delivering and was reopened
            # this many times; seconds with no system audio because of
            # it (an outage still open now included); and what macOS
            # said, as a space-free token the event log keeps (the
            # sentence is in backend.log). Zero / None on every other
            # path.
            "loopback_restarts": int(getattr(watch, "restarts", 0) or 0),
            "loopback_reopen_failures": int(
                getattr(watch, "failures", 0) or 0),
            "loopback_lost_s": (watch.lost_s(time.monotonic())
                                if watch is not None
                                else self._ended_for_s()),
            "loopback_stop_reason": (
                reason_token(watch.last_stop_reason)
                if getattr(watch, "last_stop_reason", None) else None),
            "mic_sr": int(getattr(self, "actual_sr", SAMPLE_RATE) or SAMPLE_RATE),
            "loopback_sr": int(self._loopback_sr or SAMPLE_RATE),
            "mic_start_monotonic": self.mic_start_monotonic,
            "loopback_start_monotonic": self.loopback_start_monotonic,
        }

    def _ended_for_s(self) -> float:
        ended_at = getattr(self, "_loopback_ended_at", None)
        return (round(time.monotonic() - ended_at, 3)
                if ended_at is not None else 0.0)

    @property
    def loopback_sr(self) -> int:
        """The sample rate of the loopback stream once it's open. The
        recording service needs this to resample loopback chunks for
        the LiveTranscriber."""
        return self._loopback_sr

    def start(self) -> None:
        # Before any stream exists: a device re-scan must never tear
        # PortAudio down under a stream that is opening.
        _register_capture(self)
        self._running = True
        self._chunk_count = 0
        logger.info(f"Starting capture: mic={self._mic_idx}, output={self._out_idx}")

        try:
            if self._mic_idx is not None:
                dev_info = sd.query_devices(self._mic_idx)
                self.actual_sr = int(dev_info["default_samplerate"])
                api_name = sd.query_hostapis(dev_info["hostapi"])["name"]
                logger.info(
                    f"Mic device: [{self._mic_idx}] {dev_info['name']} | "
                    f"api={api_name} "
                    f"ch={dev_info['max_input_channels']} "
                    f"sr={self.actual_sr}")

                # Ask EACH candidate what IT supports. This used to
                # compute `channels` once from the selected device and
                # reuse it for every host-API alternative — and the same
                # physical device does not report the same channel count
                # under WASAPI, MME and DirectSound. Field log
                # 2026-09-09: a headset that WASAPI called 2-channel
                # failed its own open on a driver error, then every
                # fallback asked the MME and DirectSound entries for 2
                # channels and got "Invalid number of channels
                # [PaErrorCode -9998]" five times each. The ladder varied
                # sample rate, block size and latency; the one parameter
                # that was wrong was the one it never varied.
                #
                # The plan is built in core/mic_open_plan.py — pure, and
                # therefore testable without PortAudio or a sound card,
                # which this module's sounddevice import otherwise
                # prevents.
                candidates = []
                for dev_idx in ([self._mic_idx]
                                + _find_device_alternatives(self._mic_idx)):
                    try:
                        candidates.append((dev_idx, sd.query_devices(dev_idx)))
                    except Exception as e:
                        # A device that vanished between enumeration and
                        # now (unplugged headset) is skipped, not fatal:
                        # the remaining candidates may still work.
                        logger.warning(
                            f" Skipping device [{dev_idx}] — cannot query: {e}")

                plan = build_mic_open_plan(candidates)
                logger.info(
                    f" Mic open plan: {len(plan)} attempt(s) across "
                    f"{len({a['device'] for a in plan})} device(s)")

                mic_stream = None
                mic_started = False
                last_err = None
                # The FIRST failure is the one on the device the user
                # actually chose. `last_err` is whatever the final
                # fallback said — often a different host API complaining
                # about something unrelated — so reporting only that
                # sends the reader after the wrong device.
                selected_err = None
                last_device = None
                for attempt_no, attempt in enumerate(plan, start=1):
                    dev_idx = attempt["device"]
                    if dev_idx != last_device:
                        last_device = dev_idx
                        try:
                            alt = sd.query_devices(dev_idx)
                            api_alt = sd.query_hostapis(alt["hostapi"])["name"]
                            logger.info(
                                f" Trying device [{dev_idx}] "
                                f"'{alt['name']}' via {api_alt}")
                        except Exception:
                            logger.info(f" Trying device [{dev_idx}]")

                    candidate = None
                    try:
                        logger.info(
                            f"  Mic attempt {attempt_no}/{len(plan)}: "
                            f"ch={attempt['channels']} "
                            f"sr={attempt['samplerate']} "
                            f"blocksize={attempt['blocksize']} "
                            f"latency={attempt['latency']}")
                        candidate = sd.InputStream(
                            device=dev_idx,
                            channels=attempt["channels"],
                            samplerate=attempt["samplerate"],
                            blocksize=attempt["blocksize"],
                            latency=attempt["latency"],
                            dtype="float32",
                            callback=self._mic_callback,
                        )
                        candidate.start()
                        mic_stream = candidate
                        mic_started = True
                        self.actual_sr = attempt["samplerate"]
                        self._mic_idx = dev_idx
                        logger.info(
                            f"  [OK] Mic stream opened: device=[{dev_idx}] "
                            f"sr={attempt['samplerate']}Hz "
                            f"ch={attempt['channels']} "
                            f"latency={attempt['latency']} "
                            f"blocksize={attempt['blocksize']}")
                        break
                    except Exception as e:
                        last_err = e
                        if selected_err is None and dev_idx == candidates[0][0]:
                            selected_err = e
                        logger.warning(
                            f"  [FAIL] Attempt {attempt_no} failed: {e}")
                        if candidate is not None:
                            try:
                                candidate.close()
                            except Exception as ce:
                                # The attempt's own failure is already
                                # logged above; this is cleanup of a
                                # half-open handle. Debug only — but a
                                # handle that won't close is why the
                                # NEXT attempt sees a busy device.
                                logger.debug(
                                    "  closing failed candidate: %s", ce)
                        continue

                if not mic_started:
                    if IS_MACOS:
                        hint = (
                            "On macOS this usually means the app hasn't been "
                            "granted microphone access. Open System Settings → "
                            "Privacy & Security → Microphone and toggle "
                            "Meeting Recorder on. Then quit and relaunch.")
                    else:
                        hint = (
                            "The device may be in use by another app (Teams, "
                            "Zoom, Windows Camera), disconnected, or the driver "
                            "may need a restart. Try closing other apps or "
                            "picking a different mic.")
                    if not plan:
                        # No candidate reported a usable input channel, so
                        # nothing was ever attempted. Saying "last error:
                        # None" here would send the reader looking for a
                        # failure that never happened.
                        raise RuntimeError(
                            "No usable microphone was found. The selected "
                            "device reports no input channels — it may be "
                            "unplugged, or it may be an output-only device. "
                            "Pick a different mic in Settings.")
                    detail = f"Last error: {last_err}."
                    if selected_err is not None and str(selected_err) != str(last_err):
                        detail = (f"Your selected device failed with: "
                                  f"{selected_err}. Other host APIs for the "
                                  f"same device also failed; last error: "
                                  f"{last_err}.")
                    raise RuntimeError(
                        f"All {len(plan)} mic configurations failed across "
                        f"{len({a['device'] for a in plan})} device entries. "
                        f"{detail} {hint}")

                self._streams.append(mic_stream)

            if self._out_idx is not None:
                from core.mac_system_audio import SYSTEM_AUDIO_INDEX
                if self._out_idx == SYSTEM_AUDIO_INDEX:
                    self._start_loopback_native()
                elif IS_WINDOWS and pyaudio is not None:
                    self._start_loopback_windows()
                else:
                    self._start_loopback_macos()

        except Exception:
            self._close_all_streams()
            self._running = False
            if self._loopback_sd_stream is None:
                _unregister_capture(self)
            raise

    def _start_loopback_windows(self) -> None:
        """WASAPI loopback path (pyaudiowpatch)."""
        try:
            # portaudio_new, not PyAudio() — Pa_Initialize() here used to
            # race the audio pre-warm's Pa_Terminate() and take the whole
            # process down with an access violation. This handle is
            # long-lived (it owns the loopback stream for the recording),
            # so it cannot use portaudio_session; it pairs with
            # portaudio_terminate on every teardown path below.
            self._pa = portaudio_new()
            dev_info = self._pa.get_device_info_by_index(self._out_idx)
            self._loopback_channels = int(dev_info["maxInputChannels"])
            self._loopback_sr = int(dev_info["defaultSampleRate"])
            logger.info(
                f"Loopback device (WASAPI): [{self._out_idx}] {dev_info['name']} "
                f"ch={self._loopback_channels} sr={self._loopback_sr}")

            # VARY THE FORMAT, NOT JUST THE BUFFER (field log 2026-09-15).
            #
            # This was `for buf in [0, 1024, 4096, 2048]` with `channels`
            # and `rate` read once from the device and reused on every
            # rung. A Windows install recorded a whole meeting with no
            # far-end audio because all four attempts returned
            # AUDCLNT_E_UNSUPPORTED_FORMAT — WASAPI saying "that rate /
            # channel pair is not this endpoint's mix format", which no
            # buffer size can answer. Two of the four were not even
            # distinct: `buf if buf else 1024` mapped 0 and 1024 to the
            # same call.
            #
            # The ladder now lives in core/loopback_open_plan (pure, so
            # it is testable without PortAudio) and varies rate and
            # channels, keeping today's first attempt first so a machine
            # that works keeps taking the same path.
            from core.loopback_open_plan import (
                build_loopback_open_plan, describe_attempt,
            )
            plan = build_loopback_open_plan(
                self._loopback_sr, self._loopback_channels)
            opened = False
            last_err = None
            for attempt in plan:
                try:
                    logger.info(f"  Loopback attempt {describe_attempt(attempt)}")
                    self._pa_stream = self._pa.open(
                        format=pyaudio.paFloat32,
                        channels=attempt["channels"],
                        rate=attempt["samplerate"],
                        input=True,
                        input_device_index=self._out_idx,
                        frames_per_buffer=attempt["frames_per_buffer"],
                    )
                    # The stream is open at THESE values, which may not be
                    # what the device advertised. Everything downstream —
                    # the reader thread's soundfile writer, the merge's
                    # resample, channel attribution — reads these
                    # attributes, so they have to describe the stream that
                    # actually exists rather than the one we asked for
                    # first.
                    self._loopback_sr = attempt["samplerate"]
                    self._loopback_channels = attempt["channels"]
                    opened = True
                    logger.info(
                        f"  [OK] Loopback opened {describe_attempt(attempt)}")
                    break
                except Exception as e:
                    last_err = e
                    logger.warning(
                        f"  [FAIL] Loopback {describe_attempt(attempt)} "
                        f"failed: {e}")
                    continue
            if not opened:
                raise last_err or RuntimeError(
                    f"No working loopback config after {len(plan)} attempt(s)")

            self._loopback_thread = threading.Thread(
                target=self._loopback_reader_pa, daemon=True)
            self._loopback_thread.start()
            logger.info("System audio stream started (WASAPI)")
        except Exception as e:
            self.loopback_error = str(e) or type(e).__name__
            logger.warning(f"System audio capture unavailable: {e}. Mic only.")
            self._out_idx = None
            if self._pa:
                portaudio_terminate(self._pa)
                self._pa = None

    def _start_loopback_native(self) -> None:
        """macOS system audio through ScreenCaptureKit — the same queue,
        writer thread and live-transcript tee as the BlackHole path, so
        everything downstream is unchanged."""
        from core.mac_system_audio import ScreenCaptureAudio, SAMPLE_RATE
        self._loopback_sr = SAMPLE_RATE
        self._loopback_channels = 1

        from core.loopback_gaps import GapFiller
        from core.system_audio_watch import StreamWatch
        gaps = GapFiller(SAMPLE_RATE)
        self._loopback_gaps = gaps
        watch = StreamWatch(time.monotonic(),
                            stall_after_s=NATIVE_STALL_AFTER_S,
                            retry_delays_s=NATIVE_RETRY_DELAYS_S)
        self._loopback_watch = watch

        def _on_block(gen: int, block: np.ndarray) -> None:
            if gen != self._native_gen or not self._running:
                return  # a stream that was replaced, or a recording
                        # that has stopped: the writer is closing
            now = time.monotonic()
            watch.block(now)
            # Only audio proves the stream is back, not a reopen that
            # reported success.
            self.loopback_error = None
            if self.loopback_start_monotonic is None:
                self.loopback_start_monotonic = now
            # Same wall-clock rule as the Windows reader, in case macOS
            # also pauses delivery while nothing plays. The silence goes
            # through the queue as a COUNT, not an array — an hour-long
            # gap must not become a 700 MB allocation on Apple's queue.
            # It is also what keeps the track aligned across a reopen:
            # the time the stream was down is written as silence.
            pad = gaps.before(int(len(block)), now)
            if pad:
                self._loopback_q_putter(int(pad))
            self._loopback_samples += pad + int(len(block))
            self._loopback_q_putter(block)

        def _on_stopped(gen: int, reason: str) -> None:
            if gen != self._native_gen or not self._running:
                return
            watch.stopped(reason)
            self._native_wake.set()

        def _open():
            with self._native_lock:
                self._native_gen += 1
                gen = self._native_gen
            stream = ScreenCaptureAudio(
                lambda block: _on_block(gen, block),
                on_stopped=lambda reason: _on_stopped(gen, reason))
            stream.start()
            return stream

        self._open_native_loopback = _open
        try:
            self._native_loopback = _open()
            self._loopback_thread = threading.Thread(
                target=self._loopback_writer_sd, daemon=True)
            self._loopback_thread.start()
            self._native_wake.clear()
            self._native_watch_thread = threading.Thread(
                target=self._watch_native_loopback, daemon=True)
            self._native_watch_thread.start()
            logger.info("System audio stream started (ScreenCaptureKit)")
        except Exception as e:
            self._native_loopback = None
            with self._native_lock:
                # Nothing from the stream that failed to open is wanted
                # any more: there is no writer to receive it.
                self._native_gen += 1
            self.loopback_error = str(e) or type(e).__name__
            logger.warning(f"System audio capture unavailable: {e}. "
                           f"Mic only.")
            self._out_idx = None

    def _watch_native_loopback(self) -> None:
        """Reopen the native stream when it stops delivering, for as
        long as the recording runs. WHEN is core/system_audio_watch."""
        watch = self._loopback_watch
        while self._running:
            self._native_wake.wait(NATIVE_WATCH_INTERVAL_S)
            self._native_wake.clear()
            if not self._running:
                break
            try:
                reason = watch.due(time.monotonic())
                if reason:
                    self._reopen_native_loopback(reason)
            except Exception as e:  # noqa: BLE001
                # The watch must outlive one bad pass: it is the only
                # thing that brings system audio back.
                logger.warning(f"System audio watch pass failed: {e}")

    def _reopen_native_loopback(self, reason: str) -> None:
        watch = self._loopback_watch
        with self._native_lock:
            old, self._native_loopback = self._native_loopback, None
        logger.warning(
            "System audio stopped arriving (%s) — reopening the stream "
            "(reopens so far: %d, failed attempts: %d)",
            reason, watch.restarts, watch.failures)
        if old is not None:
            try:
                old.stop()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Old system audio stream did not close: {e}")
        if not self._running:
            return  # the recording stopped while the old stream closed
        watch.opening(time.monotonic())
        try:
            new = self._open_native_loopback()
        except Exception as e:  # noqa: BLE001
            watch.reopened(time.monotonic(), ok=False)
            # Same field a refused first open uses, so the user is told
            # at once that only the microphone is being recorded.
            self.loopback_error = str(e) or type(e).__name__
            logger.warning(f"System audio could not be reopened: {e}. "
                           f"Microphone only until it can; retrying.")
            return
        with self._native_lock:
            keep = self._running
            if keep:
                self._native_loopback = new
        if not keep:
            # stop() ran while the stream was opening; it could not see
            # this one, so it is closed here.
            try:
                new.stop()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"System audio stream did not close: {e}")
            return
        watch.reopened(time.monotonic(), ok=True)
        logger.info("System audio stream reopened")

    def _start_loopback_macos(self) -> None:
        """
        BlackHole / virtual-loopback path. The "loopback" device is just an
        ordinary sounddevice input here — whatever the OS routes into it
        (which the user configures in Audio MIDI Setup or via System
        Settings → Sound → Output) appears as audio frames.
        """
        try:
            dev_info = sd.query_devices(self._out_idx)
            self._loopback_channels = min(2, int(dev_info["max_input_channels"]))
            self._loopback_sr = int(dev_info["default_samplerate"])
            logger.info(
                f"Loopback device (sounddevice): [{self._out_idx}] {dev_info['name']} "
                f"ch={self._loopback_channels} sr={self._loopback_sr}")

            # Not reopened when it stops: this only measures how much was
            # missed, so the session can say so. A virtual device delivers
            # continuously, silence included.
            from core.system_audio_watch import StreamWatch
            self._loopback_watch = StreamWatch(time.monotonic())

            self._loopback_sd_stream = sd.InputStream(
                device=self._out_idx,
                channels=self._loopback_channels,
                samplerate=self._loopback_sr,
                blocksize=0,
                latency="high",
                dtype="float32",
                callback=self._loopback_callback_sd,
            )
            self._loopback_sd_stream.start()
            # Open the WAV writer in a thread so the callback path stays
            # tight. The same callback writes frames into the writer.
            self._loopback_thread = threading.Thread(
                target=self._loopback_writer_sd, daemon=True)
            self._loopback_thread.start()
            logger.info("System audio stream started (sounddevice loopback)")
        except Exception as e:
            self.loopback_error = str(e) or type(e).__name__
            logger.warning(
                f"System audio capture unavailable on this device: {e}. "
                f"Mic only. (On macOS, install BlackHole and pick it from "
                f"the System Audio dropdown — see MAC_SETUP.md.)")
            self._out_idx = None
            self._loopback_watch = None
            if self._loopback_sd_stream is not None:
                try:
                    self._loopback_sd_stream.close()
                except Exception as e:
                    # Falling back to mic-only is already logged; this is
                    # releasing the device we just gave up on. If it
                    # sticks, the next recording finds it busy.
                    logger.debug("closing loopback stream on fallback: %s", e)
                self._loopback_sd_stream = None

    def stop(self) -> None:
        self._running = False
        with self._lock:
            self._out_buffer = None

        def _run_with_timeout(fn, timeout_s, label):
            done = threading.Event()
            def _wrap():
                try:
                    fn()
                finally:
                    done.set()
            t = threading.Thread(target=_wrap, daemon=True)
            t.start()
            if not done.wait(timeout_s):
                logger.warning(f"{label} did not finish in {timeout_s}s — abandoning")
                return False
            return True

        # Stop sounddevice mic stream (and the sd loopback if we used it).
        logger.info("[capture.stop] close mic streams …")
        sd_closed = _run_with_timeout(
            self._close_all_streams, 3.0, "close_all_streams")
        logger.info("[capture.stop] mic streams closed")

        # Mac path: also stop the dedicated loopback sd.InputStream.
        if self._loopback_sd_stream is not None:
            sd_stream = self._loopback_sd_stream
            self._loopback_sd_stream = None
            def _stop_sd():
                try:
                    sd_stream.stop()
                    sd_stream.close()
                except Exception as e:
                    logger.warning(f"Error closing sd loopback stream: {e}")
            sd_closed = (_run_with_timeout(_stop_sd, 2.0, "loopback_sd.stop")
                         and sd_closed)

        # Native macOS system audio (ScreenCaptureKit). _running is
        # already False, so a reopen in flight closes its own stream
        # (see _reopen_native_loopback); the lock decides which side
        # owns the one that exists now.
        self._native_wake.set()
        with self._native_lock:
            native = getattr(self, "_native_loopback", None)
            self._native_loopback = None
            # No stream now matches: one that a reopen in flight is
            # about to start gets a newer number still, and its blocks
            # are refused by the _running check until it is closed.
            self._native_gen += 1
        if native is not None:
            _run_with_timeout(native.stop, 4.0, "system_audio.stop")

        # Wake the loopback writer thread out of its queue wait (Mac path).
        try:
            self._loopback_q_putter(None)
        except Exception as e:
            # The sentinel is how the writer thread learns to exit. If it
            # never lands the thread lingers holding the WAV open, which
            # later reads as a truncated file rather than as this.
            logger.warning("could not signal loopback writer to stop: %s", e)

        # Windows loopback shutdown order matters.
        #
        # The reader thread (_loopback_reader_pa) is blocked inside
        # pa_stream.read(BLOCK_SIZE, ...). That read can block forever
        # when nothing is rendering to the loopback endpoint (system
        # quiet, or the user's meeting app stopped sending audio just
        # before they hit Stop). Two failure modes follow from that:
        #
        #   1. Joining the reader thread BEFORE stopping the stream
        #      times out at 2s, then we close the stream while read() is
        #      still in flight on the other thread. PyAudio /
        #      pyaudiowpatch segfaults the Python process when this
        #      happens — no traceback, just `=== backend spawn ===` in
        #      the log a few seconds later. (We saw this exact crash
        #      twice today on this user's machine — the diagnostic in
        #      recording_service.stop_recording pinpointed it.)
        #
        #   2. PyAudio.terminate() while a stream is still open is also
        #      undefined and has been observed to crash on Windows.
        #
        # Correct order:
        #   stop_stream  → makes the in-flight read() return / error
        #   join         → reader thread exits its loop now that read()
        #                  unblocked
        #   close        → safe; no other thread holds it
        #   terminate    → safe; no streams left.
        pa_stream = self._pa_stream
        self._pa_stream = None  # signal reader-loop to exit
        if pa_stream is not None:
            logger.info("[capture.stop] pa_stream.stop_stream() …")
            def _stop_pa():
                try:
                    pa_stream.stop_stream()
                except Exception as e:
                    logger.warning(f"Error stopping loopback stream: {e}")
            _run_with_timeout(_stop_pa, 2.0, "pa_stream.stop_stream")
            logger.info("[capture.stop] pa_stream stopped")

        # Now that the stream is stopped, the reader's pa_stream.read()
        # has unblocked and the loop will exit. Join it before closing
        # the stream, so close() doesn't race with an in-flight read.
        if self._loopback_thread is not None:
            logger.info("[capture.stop] join loopback reader thread …")
            # On Windows this thread reads the stream and has nothing left
            # to do. Elsewhere it writes what was captured, and gets the
            # time to finish: what it leaves behind is lost.
            join_s = 2.0 if pa_stream is not None else 10.0
            self._loopback_thread.join(timeout=join_s)
            if self._loopback_thread.is_alive():
                logger.warning(
                    "[capture.stop] loopback thread didn't exit "
                    f"in {join_s:.0f}s — abandoning")
            self._loopback_thread = None
            logger.info("[capture.stop] loopback thread joined")

        # Safe to close now — no other thread owns the stream.
        if pa_stream is not None:
            logger.info("[capture.stop] pa_stream.close() …")
            def _close_pa():
                try:
                    pa_stream.close()
                except Exception as e:
                    logger.warning(f"Error closing loopback stream: {e}")
            _run_with_timeout(_close_pa, 2.0, "pa_stream.close")
            logger.info("[capture.stop] pa_stream closed")

        if self._pa is not None:
            pa = self._pa
            self._pa = None
            logger.info("[capture.stop] pa.terminate() …")
            # portaudio_terminate, so Pa_Terminate() cannot run while a
            # device enumeration on another thread is inside
            # Pa_Initialize(). Still wrapped in _run_with_timeout: the
            # 2s guard is for a terminate that HANGS, which is a
            # different failure from the race and both are real.
            _run_with_timeout(
                lambda: portaudio_terminate(pa), 2.0, "pa.terminate"
            )
            logger.info("[capture.stop] pa terminated")
        if sd_closed:
            _unregister_capture(self)
        else:
            logger.warning(
                "[capture.stop] a stream did not close in time — device "
                "re-scan stays disabled until restart")
        logger.info(f"Audio capture stopped. Total chunks captured: {self._chunk_count}")

    def _close_all_streams(self) -> None:
        for stream in self._streams:
            try:
                stream.stop()
                stream.close()
            except Exception as e:
                logger.warning(f"Error closing stream: {e}")
        self._streams.clear()

    def _mic_callback(self, indata: np.ndarray, frames: int, time, status) -> None:
        try:
            if status:
                logger.warning(f"Mic stream status: {status}")
                # input_overflow = the driver dropped frames before this
                # callback. Count it for the sync-integrity report.
                if getattr(status, "input_overflow", False):
                    self._mic_overflows += 1
            chunk = indata.mean(axis=1) if indata.ndim > 1 else indata[:, 0].copy()
            self._mic_samples += int(len(chunk))
            if self.mic_start_monotonic is None:
                # Record the wallclock at FIRST audio frame arrival, not at
                # stream-open time — there can be hundreds of ms between
                # them on slow audio drivers. Used to compute cross-stream
                # offset against loopback_start_monotonic.
                import time as _t
                self.mic_start_monotonic = _t.monotonic()
            self._chunk_count += 1
            if self._chunk_count % 100 == 0:
                logger.info(f"Mic chunks received: {self._chunk_count}")
            self._safe_invoke(chunk)
        except Exception as e:
            logger.error(f"Error in mic callback: {e}")

    def _loopback_reader_pa(self):
        """Blocking-read loop for WASAPI loopback (Windows pyaudiowpatch path)."""
        import soundfile as sf
        logged_first = False
        try:
            writer = sf.SoundFile(
                self._loopback_wav_path, mode="w",
                samplerate=self._loopback_sr, channels=1, subtype="FLOAT")
        except Exception as e:
            logger.error(f"Could not open loopback WAV: {e}")
            return

        # WASAPI loopback sends nothing while nothing plays; without this
        # every quiet stretch was cut out of the far-end track and the
        # rest of the call slid earlier (core/loopback_gaps.py).
        from core.loopback_gaps import GapFiller
        gaps = GapFiller(self._loopback_sr)
        self._loopback_gaps = gaps

        ended = ""
        device_gone = True
        while self._running:
            try:
                if self._pa_stream is None or not self._pa_stream.is_active():
                    ended = "the stream is no longer active"
                    break
                in_data = self._pa_stream.read(BLOCK_SIZE, exception_on_overflow=False)
                audio = np.frombuffer(in_data, dtype=np.float32)
                if audio.size > BLOCK_SIZE:
                    channels = audio.size // BLOCK_SIZE
                    audio = audio.reshape(BLOCK_SIZE, channels).mean(axis=1)
                now = time.monotonic()
                if self.loopback_start_monotonic is None:
                    self.loopback_start_monotonic = now
                pad = gaps.before(int(audio.size), now)
                if pad:
                    _write_silence(writer, pad)
                    self._report_loopback_gap(pad)
                self._loopback_samples += pad + int(audio.size)
                writer.write(audio)
                # Tee to the live-transcription consumer if there is one.
                # The callback is in the recording_service thread, NOT
                # this reader thread, but it's thread-safe (push_loopback
                # uses its own lock) and very fast.
                if self._on_loopback_chunk is not None:
                    try:
                        self._on_loopback_chunk(audio)
                    except Exception as cb_err:
                        logger.debug(f"Loopback callback raised (Win path): {cb_err}")
                if not logged_first:
                    logged_first = True
                    logger.info("Loopback audio flowing")
            except Exception as e:
                ended = str(e) or type(e).__name__
                device_gone = isinstance(e, OSError)
                break

        if self._running and self._pa_stream is not None:
            # Not our stop. Usually the speaker was unplugged or switched
            # off. This used to end the thread without a word, and the
            # rest of the meeting was recorded from the microphone only.
            self._loopback_ended_at = time.monotonic()
            self.loopback_error = (
                f"Device unavailable: system audio ended ({ended})"
                if device_gone else ended)
            logger.error(f"System audio stopped mid-recording: {ended}. "
                         f"Microphone only from here.")
        writer.close()
        logger.info(f"Loopback WAV closed: {self._loopback_wav_path}")

    # ── macOS / sounddevice loopback path ──────────────────────────────
    #
    # We can't write soundfile from inside a sounddevice callback (it does
    # disk I/O which would underrun the audio thread). Instead the callback
    # pushes blocks into a queue; a worker thread drains them and writes.
    def _loopback_callback_sd(self, indata: np.ndarray, frames: int, time_, status) -> None:
        try:
            if status:
                logger.warning(f"Loopback stream status: {status}")
                if getattr(status, "input_overflow", False):
                    self._loopback_overflows += 1
            block = indata.mean(axis=1) if indata.ndim > 1 else indata[:, 0]
            if self.loopback_start_monotonic is None:
                self.loopback_start_monotonic = time.monotonic()
            watch = self._loopback_watch
            if watch is not None:
                watch.block(time.monotonic())
            self._loopback_samples += int(len(block))
            self._loopback_q_putter(np.copy(block))
        except Exception as e:
            logger.error(f"Error in loopback callback: {e}")

    #: Samples taken out of a full queue, and how many of them have been
    #: written as silence since. Two counts, each with one writer (the
    #: audio callback, the writer thread), so neither update can be lost.
    _shed_samples: int = 0
    _shed_written: int = 0

    def _loopback_q_putter(self, item):
        """Hand audio, a count of silent samples, or None to the writer.
        Never blocks and never raises: it runs on the audio callback,
        where either would end the stream mid-meeting."""
        try:
            self._loopback_queue.put_nowait(item)
            return
        except _queue.Full:
            pass
        try:
            oldest = self._loopback_queue.get_nowait()
        except _queue.Empty:
            oldest = None       # the writer has just caught up
        if oldest is not None:
            # The time it covered is still owed to the file: without it
            # everything after would sit earlier than it was said.
            silent = isinstance(oldest, int)
            self._shed_samples += oldest if silent else len(oldest)
            if not silent:
                self._loopback_drops += 1
                if self._loopback_drops in (1, 10, 100) or \
                        self._loopback_drops % 500 == 0:
                    logger.warning(
                        "System audio is arriving faster than it can be "
                        "written — replaced a block with silence (total=%d)",
                        self._loopback_drops)
        try:
            self._loopback_queue.put_nowait(item)
        except _queue.Full:
            # Another producer took the place. There is one per path, so
            # this is not expected; account for it the same way.
            if item is not None:
                self._shed_samples += (item if isinstance(item, int)
                                       else len(item))
                self._loopback_drops += 1

    def _loopback_writer_sd(self):
        """Drain the loopback queue and write frames to a WAV on disk.
        An ``int`` item is a count of silent samples to write (a gap
        filled by the native macOS path — see _start_loopback_native).

        Runs until the None that stop() puts last, not until the
        recording stops: what is still queued then was captured."""
        import soundfile as sf
        try:
            writer = sf.SoundFile(
                self._loopback_wav_path, mode="w",
                samplerate=self._loopback_sr, channels=1, subtype="FLOAT")
        except Exception as e:
            logger.error(f"Could not open loopback WAV: {e}")
            return
        logged_first = False
        try:
            while True:
                try:
                    block = self._loopback_queue.get(timeout=0.5)
                except _queue.Empty:
                    if not self._running:
                        break   # stopped, and the None never came
                    # Genuinely routine: fires every 0.5s whenever audio
                    # is quiet, so logging it would bury the log. Narrowed
                    # from `except Exception` — that also swallowed real
                    # queue failures and spun this loop forever.
                    continue
                shed = self._shed_samples - self._shed_written
                if shed:
                    self._shed_written += shed
                    _write_silence(writer, shed)
                    self._report_loopback_gap(shed)
                if block is None:
                    break
                if isinstance(block, int):
                    _write_silence(writer, block)
                    self._report_loopback_gap(block)
                    continue
                writer.write(block)
                # Tee to live transcription. We do this from the writer
                # thread (not the audio callback) so any cost from the
                # consumer doesn't risk the realtime audio callback. The
                # block is already a numpy float32 mono array.
                if self._on_loopback_chunk is not None:
                    try:
                        self._on_loopback_chunk(block)
                    except Exception as cb_err:
                        logger.debug(f"Loopback callback raised (Mac path): {cb_err}")
                if not logged_first:
                    logged_first = True
                    logger.info("Loopback audio flowing (sounddevice)")
        finally:
            try:
                writer.close()
            except Exception as e:
                # A close that fails can leave the WAV header unfinalized,
                # i.e. an unreadable recording. The user must not discover
                # that at playback with nothing in the log to explain it.
                logger.error("Loopback WAV failed to close cleanly (%s) — "
                             "the file may be truncated: %s",
                             self._loopback_wav_path, e)
            logger.info(f"Loopback WAV closed: {self._loopback_wav_path}")

    def _report_loopback_gap(self, samples: int) -> None:
        if self._on_loopback_gap is None:
            return
        try:
            self._on_loopback_gap(samples)
        except Exception as e:
            logger.debug(f"Loopback gap callback raised: {e}")

    def _safe_invoke(self, chunk: np.ndarray) -> None:
        try:
            self._on_chunk(chunk)
        except Exception as e:
            logger.error(f"Error in on_chunk callback: {e}")
