"""
Crash recovery must never touch a recording that is still running.

The capture temps of a live recording and of a crashed one look the
same on disk: ``_recording_<sid>.wav`` (and ``_loopback_<sid>.wav``) in
the shared capture dir, with no finished session WAV yet. Any backend
that starts on the same machine runs the startup sweep over that dir —
a second app instance, or a test run that boots the server. Field repro
2026-12-16: such a boot merged the first 205 s of a running recording's
mic temp into its own throwaway recordings dir and unlinked it; the real
recorder kept writing into the deleted file for another eleven minutes,
and its stop found nothing to save.

What separates the two is whether anything is still writing. Capture
writes every audio block as it arrives, so a live temp's mtime is always
fresh and a crash leftover's stops moving when its writer dies.
"""

import os
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from services.recovery_service import (
    ACTIVE_CAPTURE_WINDOW_S,
    STATUS_SKIPPED_ACTIVE,
    recover_orphans,
)
from services.session_service import SessionService
from conftest import write_sine_wav


def _statuses(results):
    return {r["session_id"]: r["status"] for r in results}


def _age(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


def test_temp_still_being_written_is_left_alone(recordings_dir: Path, tmp_path: Path):
    """The recording is open and receiving audio, exactly as
    RecordingService holds it. The sweep must skip it and leave both
    temps, and must not write a session for it."""
    capture = tmp_path / "capture"
    capture.mkdir()
    mic_path = capture / "_recording_live1.wav"
    lb_path = capture / "_loopback_live1.wav"
    write_sine_wav(lb_path, duration_s=2.0, samplerate=48000)
    block = (0.3 * np.sin(np.linspace(0, 200, 1600))).astype(np.float32)

    with sf.SoundFile(str(mic_path), mode="w", samplerate=16000,
                      channels=1, subtype="FLOAT") as writer:
        for _ in range(20):
            writer.write(block)
        svc = SessionService(str(recordings_dir))
        results = recover_orphans(
            str(recordings_dir), svc, capture_dir=str(capture))

        assert _statuses(results) == {"live1": STATUS_SKIPPED_ACTIVE}
        assert mic_path.exists()
        assert lb_path.exists()
        writer.write(block)  # the recorder carries on into the same file

    assert not (recordings_dir / "session_live1.wav").exists()
    assert not (recordings_dir / "session_live1.json").exists()
    assert sf.info(str(mic_path)).frames == 21 * len(block)


def test_same_temps_are_recovered_once_they_go_quiet(recordings_dir: Path, tmp_path: Path):
    """A crash leftover: nothing has written to it for longer than the
    window, so the sweep merges it as it always has."""
    capture = tmp_path / "capture"
    capture.mkdir()
    mic_path = write_sine_wav(capture / "_recording_old1.wav",
                              duration_s=2.0, samplerate=16000)
    lb_path = write_sine_wav(capture / "_loopback_old1.wav",
                             duration_s=2.0, samplerate=48000)
    _age(mic_path, ACTIVE_CAPTURE_WINDOW_S + 60)
    _age(lb_path, ACTIVE_CAPTURE_WINDOW_S + 60)
    svc = SessionService(str(recordings_dir))

    results = recover_orphans(str(recordings_dir), svc, capture_dir=str(capture))

    assert _statuses(results) == {"old1": "recovered"}
    assert (recordings_dir / "session_old1.wav").exists()
    assert not mic_path.exists()


def test_fresh_loopback_alone_marks_the_recording_live(recordings_dir: Path, tmp_path: Path):
    """Mic and system audio are written by different threads; a stalled
    mic with a loopback that is still moving is a live recording too."""
    capture = tmp_path / "capture"
    capture.mkdir()
    mic_path = write_sine_wav(capture / "_recording_half1.wav",
                              duration_s=2.0, samplerate=16000)
    lb_path = write_sine_wav(capture / "_loopback_half1.wav",
                             duration_s=2.0, samplerate=48000)
    _age(mic_path, ACTIVE_CAPTURE_WINDOW_S + 60)
    svc = SessionService(str(recordings_dir))

    results = recover_orphans(str(recordings_dir), svc, capture_dir=str(capture))

    assert _statuses(results) == {"half1": STATUS_SKIPPED_ACTIVE}
    assert mic_path.exists() and lb_path.exists()


def test_skipped_live_session_is_not_marked_stuck_finalizing(recordings_dir: Path, tmp_path: Path):
    """The stuck-finalizing sweep that follows the orphan loop marks
    sessions it did not handle as failed. A session skipped as live was
    handled, and its JSON must come through untouched."""
    from models.session import Session

    capture = tmp_path / "capture"
    capture.mkdir()
    write_sine_wav(capture / "_recording_fin9.wav", duration_s=2.0, samplerate=16000)
    svc = SessionService(str(recordings_dir))
    session = Session(session_id="fin9")
    session.finalize_status = "finalizing"
    svc.save(session)

    results = recover_orphans(str(recordings_dir), svc, capture_dir=str(capture))

    assert _statuses(results) == {"fin9": STATUS_SKIPPED_ACTIVE}
    assert svc.load_full("fin9").finalize_status == "finalizing"
