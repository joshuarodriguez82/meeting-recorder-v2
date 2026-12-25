"""
A half-written merge must never pass for a finished recording.

The raw capture (``_recording_<id>.wav`` / ``_loopback_<id>.wav``) is the
only complete copy of a meeting until the merge into
``session_<id>.wav`` is done. Two places delete it: the stop path, and
the startup recovery sweep. Both used to ask one question first, "does
the session WAV exist?", and the merge used to write straight to that
name. So a merge that was killed, crashed natively or ran out of disk
left a file under the final name (44 bytes in the worst case), and the
raw capture was deleted on the strength of it.

Covered here:
  * the merge appears under its final name only when complete;
  * the stop path and the sweep both read the result back, and compare
    its length with the raw capture, before deleting anything;
  * the sweep merges in a child process, inside the finalize slot, and
    leaves alone whatever this or another process is still finalizing.
"""

import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from tests._app_import import _stub_optional_modules

_stub_optional_modules()

from conftest import write_sine_wav  # noqa: E402
from models.session import Session  # noqa: E402
from services import recording_service as rs  # noqa: E402
from services import recovery_service as rec  # noqa: E402
from services.session_service import SessionService  # noqa: E402
from utils import audio_utils, finalize_gate  # noqa: E402

LATER = rec.ACTIVE_CAPTURE_WINDOW_S + 60


def _statuses(results):
    return {r["session_id"]: r["status"] for r in results}


def _header_only_wav(path: Path) -> Path:
    """What libsndfile leaves when the process dies right after opening
    the output: a valid header and no audio."""
    with sf.SoundFile(str(path), mode="w", samplerate=16000, channels=1,
                      subtype="PCM_16"):
        pass
    assert path.stat().st_size == 44
    return path


def _age(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


# ── The merge itself ────────────────────────────────────────────────

def _merge_that_dies_part_way(monkeypatch):
    real = audio_utils._resample_block
    calls = {"n": 0}

    def dying(block, a, b):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(28, "No space left on device")
        return real(block, a, b)

    monkeypatch.setattr(audio_utils, "_resample_block", dying)


def test_a_merge_that_dies_leaves_nothing_under_the_final_name(
        recordings_dir, monkeypatch):
    mic = write_sine_wav(recordings_dir / "_recording_d1.wav",
                         duration_s=30.0, samplerate=16000)
    out = recordings_dir / "session_d1.wav"
    _merge_that_dies_part_way(monkeypatch)

    with pytest.raises(OSError):
        audio_utils.finalize_recording_streaming(str(mic), None, str(out))

    assert not out.exists()
    assert sorted(p.name for p in recordings_dir.glob("session_d1*")) == []


def test_a_merge_that_dies_leaves_an_earlier_result_untouched(
        recordings_dir, monkeypatch):
    mic = write_sine_wav(recordings_dir / "_recording_d2.wav",
                         duration_s=30.0, samplerate=16000)
    out = write_sine_wav(recordings_dir / "session_d2.wav",
                         duration_s=30.0, samplerate=16000)
    before = out.read_bytes()
    _merge_that_dies_part_way(monkeypatch)

    with pytest.raises(OSError):
        audio_utils.finalize_recording_streaming(str(mic), None, str(out))

    assert out.read_bytes() == before


@pytest.mark.parametrize("problem, make", [
    (True, _header_only_wav),
    (True, lambda p: p.write_bytes(b"RIFF" + b"\0" * 40)),
    (True, lambda p: write_sine_wav(p, duration_s=5.0, samplerate=16000)),
    (False, lambda p: write_sine_wav(p, duration_s=29.5, samplerate=16000)),
])
def test_merged_wav_problem(recordings_dir, problem, make):
    mic = write_sine_wav(recordings_dir / "_recording_p.wav",
                         duration_s=30.0, samplerate=48000)
    final = recordings_dir / "session_p.wav"
    make(final)
    found = audio_utils.merged_wav_problem(str(final), str(mic))
    assert bool(found) is problem, found


# ── The stop path ───────────────────────────────────────────────────

class _Settings:
    echo_cancellation_enabled = False
    channel_attribution_enabled = False

    def __init__(self, recordings_dir):
        self.recordings_dir = str(recordings_dir)


class _Capture:
    mic_start_monotonic = None
    loopback_start_monotonic = None

    def stop(self):
        pass

    def get_capture_stats(self):
        return {"mic_sr": 16000, "loopback_sr": 16000,
                "mic_samples": 16000 * 60, "loopback_samples": 0,
                "mic_overflows": 0, "loopback_overflows": 0}


def _arm(tmp_path, sid="S1"):
    svc = rs.RecordingService(settings=_Settings(tmp_path / "recordings"))
    session = rs.Session(session_id=sid)
    session.started_at = datetime.now() - timedelta(seconds=60)
    # Stamped at start, before any file exists there (start_recording).
    session.audio_path = svc._build_audio_path(sid)
    cap = tmp_path / "capture"
    cap.mkdir(exist_ok=True)
    svc._session = session
    svc._recording = True
    svc._capture = _Capture()
    svc._chunk_count = 10
    svc._wav_temp_path = str(write_sine_wav(
        cap / f"_recording_{sid}.wav", duration_s=60.0, samplerate=16000))
    svc._loopback_temp_path = str(write_sine_wav(
        cap / f"_loopback_{sid}.wav", duration_s=60.0, samplerate=16000))
    return svc


def _finalize(result):
    """A stand-in for the finalize child: writes what ``result`` says to
    the output path, then returns or raises."""
    def _run(**kw):
        out = Path(kw["output_wav_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        return result(out)
    return staticmethod(_run)


def _killed(out):
    _header_only_wav(out)
    raise RuntimeError("finalize subprocess exited with code -11")


def _short(out):
    write_sine_wav(out, duration_s=5.0, samplerate=16000)
    return (5.0, False, None)


def _nothing(out):
    return (60.0, False, None)


@pytest.mark.parametrize("outcome", [_killed, _short, _nothing])
def test_stop_keeps_the_raw_capture_unless_the_merge_is_whole(
        tmp_path, monkeypatch, outcome):
    svc = _arm(tmp_path)
    mic, lb = svc._wav_temp_path, svc._loopback_temp_path
    monkeypatch.setattr(rs.RecordingService, "_run_finalize_subprocess",
                        _finalize(outcome))

    svc.stop_recording()

    assert Path(mic).exists(), "the only complete copy was deleted"
    assert Path(lb).exists()


def test_stop_deletes_the_raw_capture_once_the_merge_is_whole(
        tmp_path, monkeypatch):
    svc = _arm(tmp_path)
    mic, lb = svc._wav_temp_path, svc._loopback_temp_path

    def _whole(out):
        write_sine_wav(out, duration_s=60.0, samplerate=16000)
        return (60.0, True, None)

    monkeypatch.setattr(rs.RecordingService, "_run_finalize_subprocess",
                        _finalize(_whole))
    svc.stop_recording()

    assert not Path(mic).exists()
    assert not Path(lb).exists()


# ── The startup sweep ───────────────────────────────────────────────

@pytest.fixture
def capture_dir(tmp_path):
    d = tmp_path / "capture"
    d.mkdir()
    return d


def _sweep(recordings_dir, capture_dir, **kw):
    kw.setdefault("now", time.time() + LATER)
    return rec.recover_orphans(
        str(recordings_dir), SessionService(str(recordings_dir)),
        capture_dir=str(capture_dir), **kw)


def _saved_session(recordings_dir, sid, **fields):
    s = Session(session_id=sid)
    s.started_at = datetime.now()
    s.audio_path = str(recordings_dir / f"session_{sid}.wav")
    for k, v in fields.items():
        setattr(s, k, v)
    SessionService(str(recordings_dir)).save(s)
    return s


def test_sweep_merges_again_when_the_session_wav_is_a_fragment(
        recordings_dir, capture_dir):
    """Left by a backend that died just after the merge opened its
    output. The JSON is there, the WAV "exists", and the raw capture was
    deleted as a leftover."""
    write_sine_wav(capture_dir / "_recording_f1.wav",
                   duration_s=20.0, samplerate=48000)
    _header_only_wav(recordings_dir / "session_f1.wav")
    _saved_session(recordings_dir, "f1", finalize_status="finalizing")

    results = _sweep(recordings_dir, capture_dir)

    assert _statuses(results) == {"f1": "recovered"}
    assert sf.info(str(recordings_dir / "session_f1.wav")).duration \
        == pytest.approx(20.0, abs=0.1)
    assert not (capture_dir / "_recording_f1.wav").exists()


def test_a_stuck_session_with_an_empty_wav_is_reported_failed(
        recordings_dir, capture_dir):
    _header_only_wav(recordings_dir / "session_f2.wav")
    _saved_session(recordings_dir, "f2", finalize_status="finalizing")

    results = _sweep(recordings_dir, capture_dir)

    assert _statuses(results) == {"f2": "finalize_marked_failed_no_recovery"}


def test_sweep_waits_for_a_finalize_that_is_running(
        recordings_dir, capture_dir):
    """Two merges at once compete with a live recording for the CPU; the
    slot exists so that never happens, and the sweep did not take it."""
    write_sine_wav(capture_dir / "_recording_q1.wav",
                   duration_s=2.0, samplerate=16000)
    done = threading.Event()
    results = []

    def _run():
        results.extend(_sweep(recordings_dir, capture_dir))
        done.set()

    with finalize_gate.finalize_slot():
        t = threading.Thread(target=_run, daemon=True)
        t.start()
        assert not done.wait(1.0), "the sweep merged beside a finalize"
        assert not (recordings_dir / "session_q1.wav").exists()
    assert done.wait(30)
    assert _statuses(results) == {"q1": "recovered"}


def test_a_capture_that_crashes_the_merge_costs_one_session(
        recordings_dir, capture_dir, monkeypatch):
    """In-process, a native crash here took the backend down on every
    launch. In a child it is an exit code."""
    write_sine_wav(capture_dir / "_recording_c1.wav",
                   duration_s=2.0, samplerate=16000)
    write_sine_wav(capture_dir / "_recording_c2.wav",
                   duration_s=2.0, samplerate=16000)
    real = rec.run_finalize_subprocess

    def _child(**kw):
        if "c1" in kw["mic_wav_path"]:
            raise RuntimeError("finalize subprocess exited with code -11")
        return real(**kw)

    monkeypatch.setattr(rec, "run_finalize_subprocess", _child)
    statuses = _statuses(_sweep(recordings_dir, capture_dir))

    assert statuses["c1"].startswith("merge_failed")
    assert statuses["c2"] == "recovered"
    assert (capture_dir / "_recording_c1.wav").exists()


@pytest.mark.parametrize("scratch", [
    "_aecmic_session_a1.4242.tmp.wav",
    "_lb16k_session_a1.4242.tmp.wav",
    "_aecmic_session_a1.tmp.wav",
])
def test_a_fresh_intermediate_marks_the_session_live(
        recordings_dir, capture_dir, scratch):
    """The mic file stops changing at Stop. A finalize still running in
    another process shows only in the files it is writing."""
    mic = write_sine_wav(capture_dir / "_recording_a1.wav",
                         duration_s=2.0, samplerate=16000)
    _age(mic, 600)
    write_sine_wav(capture_dir / scratch, duration_s=1.0, samplerate=16000)

    results = _sweep(recordings_dir, capture_dir, now=time.time())

    assert _statuses(results) == {"a1": rec.STATUS_SKIPPED_ACTIVE}
    assert mic.exists()
    assert (capture_dir / scratch).exists()


def test_abandoned_intermediates_are_removed(recordings_dir, capture_dir):
    left = [capture_dir / "_aecmic_session_z1.4242.tmp.wav",
            capture_dir / "_lb16k_session_z1.4242.tmp.wav",
            recordings_dir / "session_z1.wav.4242.partial"]
    for f in left:
        f.write_bytes(b"RIFF" + b"\0" * 100)

    _sweep(recordings_dir, capture_dir)

    assert [f.name for f in left if f.exists()] == []


def test_intermediates_of_a_busy_session_are_kept_however_old(
        recordings_dir, capture_dir):
    f = capture_dir / "_aecmic_session_b1.4242.tmp.wav"
    f.write_bytes(b"RIFF" + b"\0" * 100)

    _sweep(recordings_dir, capture_dir, active_session_ids={"b1"})

    assert f.exists()


def test_a_meeting_that_started_during_the_sweep_is_not_called_stuck(
        recordings_dir, capture_dir):
    """The sweep can run for minutes. The busy set is read again before
    looking for sessions stuck in "finalizing"."""
    busy = [set(), {"n1"}]
    _saved_session(recordings_dir, "n1", finalize_status="finalizing")

    results = _sweep(recordings_dir, capture_dir,
                     active_session_ids=lambda: busy.pop(0) if len(busy) > 1
                     else busy[0])

    assert results == []
    assert SessionService(str(recordings_dir)).load_full(
        "n1").finalize_status == "finalizing"


def test_a_cancelled_recheck_never_runs():
    ran = threading.Event()
    rec.schedule_recheck(0.2, ran.set)
    rec.cancel_recheck()
    assert not ran.wait(0.5)
