"""
Starts and stops of one RecordingService must not run into each other.

stop_recording() clears its "recording" flag early, on purpose: the
finalize that follows takes minutes and the next back-to-back meeting has
to be able to start. But the flag was cleared BEFORE the streams, the
live transcriber and the WAV writer were closed, and nothing serialised
the two calls. So:

  * a meeting starting in those seconds found the old transcriber still
    running, did not start its own, and lost its live transcript when the
    old stop reached it;
  * two starts at once (a double click, or a click and the calendar
    auto-recorder) both passed the "already recording?" check and opened
    the devices twice;
  * two stops at once (the Stop button, the watchdog timer and the status
    poll all stop) finalized one recording twice, or stopped the meeting
    that had just begun.

These drive the real start_recording() / stop_recording() with a fake
device underneath.
"""

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from tests._app_import import _stub_optional_modules

_stub_optional_modules()

from conftest import write_sine_wav  # noqa: E402
from services import recording_service as rs  # noqa: E402
from utils import session_activity  # noqa: E402


class _Settings:
    echo_cancellation_enabled = False
    channel_attribution_enabled = False
    live_transcription_enabled = True
    live_speaker_labels_enabled = False
    live_vad_enabled = True
    whisper_language = "en"
    hard_cap_hours = 0
    silence_warn_min = 0
    silence_stop_min = 0

    def __init__(self, recordings_dir):
        self.recordings_dir = str(recordings_dir)


class _Device:
    """Stands in for core.audio_capture.AudioCapture. ``opened`` lists
    every instance; ``start_gate`` / ``stop_gate`` hold a call part-way,
    where the real one spends its time in the driver."""

    opened: list = []
    start_gate = None
    stop_gate = None
    stop_entered = None

    loopback_error = None
    mic_start_monotonic = 1.0
    loopback_start_monotonic = None
    loopback_sr = 16000
    actual_sr = 16000

    def __init__(self, on_chunk, **kwargs):
        self.on_chunk = on_chunk

    def start(self):
        type(self).opened.append(self)
        if type(self).start_gate is not None:
            type(self).start_gate.wait(5)

    def stop(self):
        if type(self).stop_entered is not None:
            type(self).stop_entered.set()
        if type(self).stop_gate is not None:
            type(self).stop_gate.wait(5)

    def get_capture_stats(self):
        return {"mic_sr": 16000, "loopback_sr": 16000, "mic_samples": 16000,
                "loopback_samples": 0, "mic_overflows": 0,
                "loopback_overflows": 0}

    def hear(self, seconds=2.0):
        """Deliver microphone audio the way the driver does."""
        block = (0.2 * np.sin(np.linspace(0, 400, 1600))).astype(np.float32)
        for _ in range(int(seconds * 10)):
            self.on_chunk(block)


@pytest.fixture
def device(monkeypatch):
    class Device(_Device):
        opened = []
    monkeypatch.setattr(rs, "AudioCapture", Device)
    return Device


@pytest.fixture
def finalized(monkeypatch):
    """Records every finalize and produces a whole session WAV."""
    calls = []

    def _run(**kw):
        calls.append(kw)
        write_sine_wav(Path(kw["output_wav_path"]), duration_s=2.0,
                       samplerate=16000)
        return (2.0, False, None)

    monkeypatch.setattr(rs.RecordingService, "_run_finalize_subprocess",
                        staticmethod(_run))
    return calls


@pytest.fixture
def svc(tmp_path, device, finalized):
    (tmp_path / "recordings").mkdir()
    service = rs.RecordingService(settings=_Settings(tmp_path / "recordings"))
    yield service
    device.start_gate = device.stop_gate = None
    if service.is_recording:
        service.stop_recording()


def _start(svc):
    return svc.start_recording(mic_device_index=0, output_device_index=None)


def _in_thread(fn):
    box = {}

    def _run():
        try:
            box["result"] = fn()
        except Exception as e:  # noqa: BLE001
            box["error"] = e

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t, box


# ── Start against start ─────────────────────────────────────────────

def test_two_starts_at_once_open_the_devices_once(svc, device):
    device.start_gate = threading.Event()
    a, box_a = _in_thread(lambda: _start(svc))
    b, box_b = _in_thread(lambda: _start(svc))
    time.sleep(0.2)
    device.start_gate.set()
    a.join(5), b.join(5)

    boxes = [box_a, box_b]
    assert len(device.opened) == 1
    assert sum("result" in x for x in boxes) == 1
    [error] = [x["error"] for x in boxes if "error" in x]
    assert isinstance(error, rs.RecordingInProgressError)


def test_a_start_that_fails_leaves_nothing_behind(svc, device, monkeypatch):
    handlers = list(logging.getLogger().handlers)
    monkeypatch.setattr(device, "start", lambda self: 1 / 0)

    with pytest.raises(RuntimeError, match="Failed to start audio capture"):
        _start(svc)

    assert not svc.is_recording
    assert logging.getLogger().handlers == handlers, (
        "the failed recording's log file is still attached to the root "
        "logger and would collect every later line")


def test_a_recording_is_in_memory_until_it_is_said_to_be_saved(svc, device):
    """What an edit during and after the call is also made to."""
    first = _start(svc)
    assert svc.unsaved_session(first.session_id) is first
    svc.stop_recording()
    second = _start(svc)
    assert svc.unsaved_session(first.session_id) is first
    svc.session_saved(first.session_id)
    assert svc.unsaved_session(first.session_id) is None
    assert svc.unsaved_session(second.session_id) is second


def test_a_start_that_fails_is_not_kept_in_memory(svc, device, monkeypatch):
    monkeypatch.setattr(device, "start", lambda self: 1 / 0)
    with pytest.raises(RuntimeError):
        _start(svc)
    assert svc._unsaved == {}


# ── Start against stop ──────────────────────────────────────────────

def test_a_meeting_starting_during_a_stop_keeps_its_own_transcriber(
        svc, device):
    """The start arrives while the last recording is closing its
    streams. It must come up with a live transcriber of its own, and the
    old stop must not switch that one off."""
    _start(svc)
    device.opened[0].hear()
    first = svc.live_transcriber
    device.stop_gate = threading.Event()
    device.stop_entered = threading.Event()

    stop, _ = _in_thread(svc.stop_recording)
    assert device.stop_entered.wait(5)
    start, box = _in_thread(lambda: _start(svc))
    time.sleep(0.2)
    device.stop_gate.set()
    stop.join(10), start.join(10)

    assert "error" not in box
    assert svc.is_recording
    assert svc.live_transcriber is not first
    assert svc.live_transcriber.is_running
    assert not first.is_running


def test_the_last_meetings_final_words_stay_out_of_the_next_one(svc, device):
    """The old worker transcribes its last seconds after Stop, by which
    time the next meeting may be running."""
    _start(svc)
    device.opened[0].hear()
    first = svc.live_transcriber
    svc.stop_recording()
    _start(svc)

    first._publish({"id": 1, "start": 0.0, "end": 1.0,
                    "text": "from the last meeting", "speaker": "you"})

    assert svc.live_transcriber.all_segments() == []


def test_each_recording_gets_its_own_speaker_tracker(svc, monkeypatch):
    """Built from Settings at Start, so switching live speaker labels on
    or off applies to the next recording, not after a restart."""
    trackers = iter([object(), None])
    monkeypatch.setattr(svc, "_build_live_speaker_tracker",
                        lambda: next(trackers))
    _start(svc)
    assert svc.live_transcriber.speaker_tracker is not None
    svc.stop_recording()
    _start(svc)
    assert svc.live_transcriber.speaker_tracker is None


# ── Stop against stop ───────────────────────────────────────────────

def test_two_stops_at_once_finalize_once_and_report_once(
        svc, device, finalized):
    session = _start(svc)
    device.opened[0].hear()
    device.stop_gate = threading.Event()
    threads = [_in_thread(svc.stop_recording) for _ in range(3)]
    time.sleep(0.2)
    device.stop_gate.set()
    for t, _ in threads:
        t.join(10)

    assert len(finalized) == 1
    results = [box["result"] for _, box in threads]
    assert [r for r in results if r is not None] == [session], (
        "every caller processes what it gets back, so only one may get it")


def test_a_late_verdict_does_not_stop_the_next_meeting(svc, device):
    """The watchdog decided about meeting A. By the time its stop runs, A
    has been stopped by hand and B is recording."""
    a = _start(svc)
    device.opened[0].hear()
    verdict = svc.watchdog_tick()
    assert verdict["session_id"] == a.session_id
    svc.stop_recording()
    b = _start(svc)

    assert svc.stop_recording(verdict["session_id"]) is None

    assert svc.is_recording
    assert svc.current_session is b


# ── What crash recovery is told ─────────────────────────────────────

def test_a_session_is_busy_until_after_its_finalize(svc, device, monkeypatch):
    seen = {}

    def _run(**kw):
        seen["finalizing"] = set(session_activity.busy_session_ids())
        raise RuntimeError("finalize subprocess exited with code -11")

    monkeypatch.setattr(rs.RecordingService, "_run_finalize_subprocess",
                        staticmethod(_run))
    session = _start(svc)
    sid = session.session_id
    device.opened[0].hear()
    assert sid in session_activity.busy_session_ids()

    svc.stop_recording()

    assert sid in seen["finalizing"]
    assert sid in session_activity.busy_session_ids(), (
        "the caller has not written the final state yet")
    monkeypatch.setattr(session_activity, "GRACE_S", -1.0)
    assert sid not in session_activity.busy_session_ids()


def test_a_cut_off_file_is_not_a_finished_recording(svc, device, monkeypatch):
    """The child reported success and left a part of the meeting. Called
    ready, that part was transcribed as if it were the whole."""
    def _run(**kw):
        write_sine_wav(Path(kw["mic_wav_path"]), duration_s=60.0,
                       samplerate=16000)
        write_sine_wav(Path(kw["output_wav_path"]), duration_s=2.0,
                       samplerate=16000)
        return (2.0, False, None)

    monkeypatch.setattr(rs.RecordingService, "_run_finalize_subprocess",
                        staticmethod(_run))
    _start(svc)
    mic = Path(svc._wav_temp_path)
    device.opened[0].hear()
    session = svc.stop_recording()

    assert session.finalize_status == "failed"
    assert "not whole" in session.finalize_error
    assert mic.exists(), "recovery needs it at the next start"


# ── Microphone-only: by choice, or by accident ──────────────────────

def test_a_missing_speaker_is_a_warning_live_and_on_the_session(svc, device):
    """The user records from a speaker that was not there. Nothing about
    the devices that did open can say so."""
    svc.start_recording(0, None, missing_output="Headset")
    levels = svc.get_capture_levels()
    assert levels["capture_warning_code"] == "system_audio_unavailable"
    device.opened[0].hear()
    session = svc.stop_recording()
    assert "Other participants were not recorded" in session.capture_warning


def test_a_microphone_only_recording_by_choice_has_no_warning(svc, device):
    svc.start_recording(0, None, missing_output="Headset")
    svc.stop_recording()
    svc.start_recording(0, None, conference_room_mode=True)
    assert svc.get_capture_levels()["capture_warning"] is None
    device.opened[-1].hear()
    assert svc.stop_recording().capture_warning is None


# ── The timers that stop a recording ────────────────────────────────

class _Clocks:
    """datetime for recording_service, with a wall clock that can jump."""
    def __init__(self, monkeypatch):
        self.passed = timedelta(0)
        self.jumped = timedelta(0)
        clocks = self

        class _Datetime(datetime):
            @classmethod
            def now(cls, tz=None):
                true = datetime.now(timezone.utc) + clocks.passed
                if tz is not None:
                    return true.astimezone(tz)
                return true.replace(tzinfo=None) + clocks.jumped
        monkeypatch.setattr(rs, "datetime", _Datetime)


@pytest.mark.parametrize("jump_h", [1, -1, 9])
def test_a_clock_change_does_not_stop_the_meeting(svc, device, monkeypatch,
                                                  jump_h):
    """Daylight saving, or a laptop that crosses into another zone."""
    svc._settings.silence_stop_min = 3
    svc._settings.hard_cap_hours = 4
    clocks = _Clocks(monkeypatch)
    session = _start(svc)
    session.started_at = rs.datetime.now()
    device.opened[0].hear()
    clocks.jumped = timedelta(hours=jump_h)
    clocks.passed = timedelta(minutes=1)
    assert svc.watchdog_tick()["should_auto_stop"] is False
    # And real silence after the change still ends it, on time.
    clocks.passed = timedelta(minutes=2, seconds=50)
    assert svc.watchdog_tick()["should_auto_stop"] is False
    clocks.passed = timedelta(minutes=3, seconds=10)
    verdict = svc.watchdog_tick()
    assert verdict["should_auto_stop"] and verdict["reason"] == "dead_air"


def test_a_stall_is_logged_once_a_minute_not_once_a_poll(
        svc, device, monkeypatch, caplog):
    clocks = _Clocks(monkeypatch)
    _start(svc)
    device.opened[0].hear()
    with caplog.at_level(logging.CRITICAL):
        for second in range(40, 170, 2):
            clocks.passed = timedelta(seconds=second)
            warned = svc.watchdog_tick()["warnings"]
            assert any(w["code"] == "capture_stalled" for w in warned)
    assert len([r for r in caplog.records
                if "CAPTURE_STALLED" in r.message]) == 3


def test_one_bad_block_does_not_silence_the_level_meter(svc, device):
    _start(svc)
    device.opened[0].on_chunk(np.full(1600, np.nan, dtype=np.float32))
    device.opened[0].hear()
    assert svc.get_capture_levels()["mic_level"] > 0


# ── The routes ──────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch, svc):
    from fastapi.testclient import TestClient
    from tests._app_import import import_app
    app = import_app()
    import server
    monkeypatch.setattr(server.svc, "load_settings", lambda *a, **k: None)
    monkeypatch.setattr(server.svc, "recording_svc", svc)
    monkeypatch.setattr(server.svc, "settings", None)
    monkeypatch.setattr(server, "_write_last_devices", lambda *a: None)
    monkeypatch.setattr(server, "_AUTH_DISABLED", True)
    return TestClient(app), server


def test_losing_a_start_race_is_a_conflict_not_a_crash(client, monkeypatch):
    http, server = client

    def lost(req):
        raise rs.RecordingInProgressError("A recording is already in progress.")

    monkeypatch.setattr(server, "_start_recording_sync", lost)
    r = http.post("/recording/start", json={"mic_device_index": 0})
    assert r.status_code == 409


def test_losing_a_stop_race_is_a_conflict_not_a_crash(
        client, svc, device, monkeypatch):
    http, server = client
    _start(svc)
    monkeypatch.setattr(server, "_stop_recording_sync", lambda sid=None: None)
    r = http.post("/recording/stop")
    assert r.status_code == 409


def test_the_stop_route_names_the_recording_it_means(
        client, svc, device, monkeypatch):
    http, server = client
    session = _start(svc)
    asked = []
    monkeypatch.setattr(server, "_stop_recording_sync",
                        lambda sid=None: asked.append(sid))
    http.post("/recording/stop")
    assert asked == [session.session_id]


def test_the_file_on_disk_knows_the_meeting_from_the_start(
        client, svc, device, tmp_path, monkeypatch):
    """A crash mid-meeting is recovered from this file. It was written
    before the name, client and invite were known, and not again."""
    import json
    _, server = client
    from routers.recording import StartRecordingRequest
    session = server._start_recording_sync(StartRecordingRequest(
        mic_device_index=0, meeting_name="Weekly sync", client="Acme",
        attendees=["Doe, Jane [EMEA]"], organizer="Roe, Richard"))
    saved = json.loads((tmp_path / "recordings" /
                        f"session_{session.session_id}.json").read_text())
    assert saved["display_name"] == "Weekly sync"
    assert saved["client"] == "Acme"
    assert saved["attendees"] == ["Doe, Jane [EMEA]"]
