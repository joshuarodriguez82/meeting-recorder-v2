"""Run one WAV merge in a child process.

Used by both call sites that turn capture temps into a session WAV: the
stop path (services/recording_service.py) and the startup recovery sweep
(services/recovery_service.py). It lives here, and not on
RecordingService, so recovery can use it without importing the ML
engines.
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - fixed argv, this repo's own script
import sys
from pathlib import Path
from typing import Optional

from utils.finalize_gate import below_normal_priority_kwargs
from utils.logger import get_logger

logger = get_logger(__name__)

#: Added to the child's nice value on macOS and Linux.
FINALIZE_NICE = 10

#: The longest merges on record took 278 s with echo cancellation on, for
#: recordings of about an hour. The limit exists to free the finalize
#: slot from a child that will never return, not to police slow ones, so
#: it is far above that and grows with the recording.
FINALIZE_TIMEOUT_MIN_S = 1800.0


def finalize_timeout_s(mic_wav_path: str) -> float:
    """How long a merge of this recording may take: half an hour, or the
    length of the recording if that is longer."""
    from utils.audio_utils import wav_byte_implied_duration
    try:
        length_s = float(wav_byte_implied_duration(mic_wav_path))
    except Exception:  # noqa: BLE001 - an unreadable header is not a reason to fail here
        length_s = 0.0
    return max(FINALIZE_TIMEOUT_MIN_S, length_s)


def run_finalize_subprocess(
    mic_wav_path: str,
    loopback_wav_path: Optional[str],
    output_wav_path: str,
    target_sr: int,
    loopback_start_offset_s: Optional[float],
    echo_cancellation_enabled: bool = False,
    channel_attribution_enabled: bool = False,
    conference_room_mode: bool = False,
) -> tuple[float, bool, Optional[dict]]:
    """Run the WAV merge in a subprocess instead of in-process.

    SURVIVES-NATIVE-CRASH DESIGN (v2.12): finalize reads two big
    WAVs, resamples one with scipy, and streams a mixed PCM_16
    output — every step is a C extension. A native crash in any
    of them used to take the entire Python backend down (the
    2026-06-15 8B88C1C3 STATUS_ACCESS_VIOLATION). v2.11.1 fixed
    the SPECIFIC cause we observed (Google Drive contention on
    the intermediate temp), but the broader single-point-of-
    failure remained.

    Running finalize as a child process makes any future native
    crash here ISOLATED: the parent observes a non-zero exit
    code, logs the cause, leaves the temp WAVs on disk, raises
    ``RuntimeError`` — and the backend keeps running. The session
    stub written by ``RecordingService`` ensures the row stays
    in the Sessions list with one-click recovery.

    Spawned with the same Python that runs the parent backend
    (``sys.executable``), so we get exactly the same numpy /
    scipy / soundfile / cffi build — no version skew.

    Returns ``(duration_s, loopback_mixed, aec_outcome)`` on success.
    ``aec_outcome`` is the dict parsed from the child's ``AEC_RESULT``
    stdout line, or ``None`` if the child never emitted one (either
    AEC wasn't requested, or it was requested but no decision came
    back — the caller must tell those two apart using the
    ``echo_cancellation_enabled`` flag it passed in, exactly like the
    "document hits as Untitled" / "extension posts as never posted"
    failure mode this codebase has hit before: an unreadable outcome
    must never quietly render as a clean one).

    Both the child's stdout and stderr are mirrored into
    backend.log at INFO level (bounded to the tail 4000 chars each)
    — this is the ONLY way the child's log lines (including
    audio_utils.py's "Offline AEC decision: ..." line, which uses
    the same get_logger() that always logs to the child's STDOUT)
    ever reach backend.log at all; earlier versions only mirrored
    stderr, so every log line the child emitted via logger.info(...)
    was silently dropped — a field pull for AEC decisions came back
    with nothing despite two AEC-enabled finalizes provably running.

    Raises ``RuntimeError`` on any failure, including subprocess
    crash — the message includes the exit code (negative numbers
    on POSIX = signal; large positive on Windows = NTSTATUS like
    0xC0000005 for STATUS_ACCESS_VIOLATION) and a tail of stderr.
    """
    script_path = (
        Path(__file__).resolve().parents[1] / "scripts" / "finalize_audio.py"
    )
    # Say what is missing, in words. A None here used to surface as
    # `TypeError: sequence item 2: expected str instance, NoneType
    # found` — from the LOG LINE below, not the merge — which is all
    # that was reported when a recording was lost on 2026-09-15. The caller
    # preserves the temps for recovery on any exception; this only
    # makes the reason readable in the session and the log.
    missing = [name for name, value in (("microphone recording",
                                         mic_wav_path),
                                        ("output path", output_wav_path))
               if not value]
    if missing:
        raise RuntimeError(
            f"Finalize was started without a {' or '.join(missing)} — "
            f"nothing to merge. The temp files are kept for recovery.")
    argv = [
        sys.executable,
        str(script_path),
        "--mic", mic_wav_path,
        "--loopback", loopback_wav_path or "",
        "--output", output_wav_path,
        "--target-sr", str(target_sr),
        "--offset",
        "" if loopback_start_offset_s is None
            else f"{loopback_start_offset_s:.6f}",
        "--nice", str(FINALIZE_NICE),
    ]
    if echo_cancellation_enabled:
        argv.append("--echo-cancellation")
    if channel_attribution_enabled:
        # Deliberately NOT part of the stdout result protocol: the
        # child's output is a sidecar file next to the merged WAV
        # (which is what the later, out-of-process diarization run
        # reads), and its one-line summary reaches backend.log via
        # the stdout mirroring below. Nothing in this method's
        # control flow depends on it, so nothing here can break
        # when attribution fails.
        argv.append("--channel-attribution")
        if conference_room_mode:
            argv.append("--conference-room")
    logger.info(
        f"[finalize-subprocess] spawn {' '.join(map(str, argv[1:]))}"
    )
    # NEVER-OUTRANK-LIVE-CAPTURE (field data 2026-08): even the one
    # finalize the gate lets through must not compete on equal footing
    # with a live recording's capture thread for CPU cores, because that
    # contention is what drops frames in a meeting that is still
    # happening. Windows takes the hint as a creation flag; elsewhere the
    # child lowers its own priority (--nice above). Either way it is a
    # hint: if the flag makes the spawn itself fail, retry once at normal
    # priority rather than losing the recording's audio over it.
    #
    # encoding/errors: both ends are told to use UTF-8. Left to itself,
    # Windows uses the ANSI code page, and a character outside it in a
    # path or a message raised UnicodeDecodeError here, which turned a
    # merge that had SUCCEEDED into a failed one.
    #
    # timeout: this runs inside the process-wide finalize slot, so a
    # child that never returned would leave every later recording
    # "queued" until the app was restarted.
    run_kwargs = dict(
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=finalize_timeout_s(mic_wav_path),
        env={**os.environ, "PYTHONIOENCODING": "utf-8:replace"},
    )
    priority_kwargs = below_normal_priority_kwargs()
    try:
        try:
            proc = subprocess.run(  # nosec B603 - fixed argv, no shell
                argv, **run_kwargs, **priority_kwargs)
        except (OSError, ValueError) as e:
            if not priority_kwargs:
                raise
            logger.warning(
                f"[finalize-subprocess] spawn with below-normal "
                f"priority failed ({e}); retrying at normal "
                f"priority")
            proc = subprocess.run(  # nosec B603 - fixed argv, no shell
                argv, **run_kwargs)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(
            f"finalize subprocess did not finish within "
            f"{e.timeout:.0f}s and was stopped. The temp files are kept "
            f"for recovery.") from e
    except OSError as e:
        raise RuntimeError(
            f"could not spawn finalize subprocess: {e}") from e

    if proc.stderr:
        # Mirror child stderr into backend.log so its diagnostics
        # are visible at the same level the inline call's logs
        # used to land at. Trim to keep huge tracebacks bounded.
        tail = proc.stderr[-4000:]
        logger.info(f"[finalize-subprocess] stderr:\n{tail}")

    if proc.stdout:
        # Mirror child stdout too. utils.logger.get_logger's handler
        # is a StreamHandler(sys.stdout), so EVERY logger.info(...)
        # call the child makes (including audio_utils.py's "Offline
        # AEC decision: ..." line) lands here, not in stderr — before
        # this, only stderr was mirrored, so that entire log stream
        # was silently discarded past the single machine-parsed
        # RESULT line. Trimmed the same way stderr is.
        tail = proc.stdout[-4000:]
        logger.info(f"[finalize-subprocess] stdout:\n{tail}")

    if proc.returncode != 0:
        raise RuntimeError(
            f"finalize subprocess exited with code {proc.returncode} "
            f"(stderr tail: {proc.stderr[-400:]!r})"
        )

    # Parse "RESULT duration_s=X loopback_mixed=Y" and the optional
    # "AEC_RESULT <json>" line from stdout. Scan every line (not
    # break-on-first) so AEC_RESULT can appear before or after
    # RESULT.
    duration_s = 0.0
    loopback_mixed = False
    aec_outcome: Optional[dict] = None
    result_found = False
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("RESULT "):
            kv = dict(
                part.split("=", 1) for part in line.split()[1:]
                if "=" in part
            )
            try:
                duration_s = float(kv.get("duration_s", "0"))
            except ValueError:
                duration_s = 0.0
            loopback_mixed = kv.get("loopback_mixed", "false") == "true"
            result_found = True
        elif line.startswith("AEC_RESULT "):
            try:
                aec_outcome = json.loads(line[len("AEC_RESULT "):])
            except (ValueError, TypeError) as e:
                # Malformed JSON is exactly the "unreadable outcome"
                # case — must not silently look like "no AEC" or
                # "AEC accepted". Leave aec_outcome as None; the
                # caller (which knows whether AEC was requested)
                # is responsible for recording that distinctly.
                logger.warning(
                    f"[finalize-subprocess] could not parse "
                    f"AEC_RESULT line ({e}): {line[:200]!r}")
                aec_outcome = None

    if not result_found:
        raise RuntimeError(
            f"finalize subprocess exited 0 but emitted no RESULT line "
            f"(stdout tail: {proc.stdout[-200:]!r})"
        )

    return duration_s, loopback_mixed, aec_outcome
