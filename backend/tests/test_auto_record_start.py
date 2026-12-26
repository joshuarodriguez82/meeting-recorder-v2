"""A meeting auto-record should have recorded, and did not.

Three ways that used to pass without a word:
  - the start failed (microphone switched on a minute late, a device
    busy): the meeting had already been ticked off, so it was never
    tried again;
  - the speaker the user records from was unplugged: only the microphone
    was recorded, filed as conference-room mode, which means "everyone is
    in the room" and turns the missing-audio warnings off;
  - the headset was connected after the app started: the device list was
    from launch, so it was "not there".
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from tests._app_import import import_app

app = import_app()   # stubs the optional modules, so before the rest
import server  # noqa: E402
from core.capture_health import SYSTEM_AUDIO_UNAVAILABLE  # noqa: E402
from services.auto_record_service import AutoRecordService  # noqa: E402


# ── the loop ────────────────────────────────────────────────────────

def _meeting(subject="Acme sync", started_min_ago=1):
    now = datetime.now()
    return {"subject": subject,
            "start": now - timedelta(minutes=started_min_ago),
            "end": now + timedelta(minutes=30)}


class _Loop:
    def __init__(self, *meetings, fail=None):
        self.fail = fail
        self.recording = False
        self.started, self.reported = [], []
        self.service = AutoRecordService(
            get_upcoming_meetings=lambda h: [],
            get_todays_meetings=lambda: list(meetings),
            is_recording=lambda: self.recording,
            start_recording=self._start,
            is_enabled=lambda: True,
            on_start_failed=lambda m, e: self.reported.append(str(e)))

    def _start(self, m):
        self.started.append(m["subject"])
        if self.fail:
            raise self.fail

    def poll(self, times=1):
        for _ in range(times):
            asyncio.run(self.service._tick())


def test_a_start_that_failed_is_tried_again_and_reported():
    loop = _Loop(_meeting(), fail=RuntimeError("device busy"))
    loop.poll()
    assert loop.reported == ["device busy"]
    loop.fail = None
    loop.poll(3)
    assert loop.started == ["Acme sync"] * 2, "retried once, then handled"


def test_a_start_that_never_works_is_given_up_on():
    loop = _Loop(_meeting(), fail=RuntimeError("device busy"))
    loop.poll(AutoRecordService.MAX_START_ATTEMPTS + 5)
    assert len(loop.started) == AutoRecordService.MAX_START_ATTEMPTS


def test_one_meeting_that_will_not_start_does_not_block_another():
    loop = _Loop(_meeting("Broken", 5), _meeting("Fine", 1))

    def start(m):
        loop.started.append(m["subject"])
        if m["subject"] == "Broken":
            raise RuntimeError("no")
    loop.service._start_recording = start
    loop.poll()
    assert loop.started == ["Broken", "Fine"]


def test_losing_to_a_manual_start_is_not_a_failure():
    loop = _Loop(_meeting())

    def start(m):
        loop.started.append(m["subject"])
        loop.recording = True
        raise RuntimeError("A recording is already in progress.")
    loop.service._start_recording = start
    loop.poll()
    loop.recording = False
    loop.poll(2)
    assert loop.started == ["Acme sync"]
    assert loop.reported == []


# ── which devices it records from ───────────────────────────────────

class _Devices:
    """The device lists, and what a re-scan adds to them."""
    def __init__(self, monkeypatch, *, inputs, outputs, after_rescan=(),
                 fallback=None, saved_mic="Mic", saved_out="Headset"):
        self.starts = []
        self.inputs, self.outputs = dict(inputs), dict(outputs)

        def rescan():
            for name, idx in after_rescan:
                self.inputs[name] = self.outputs[name] = idx
        monkeypatch.setattr(server, "_read_last_devices", lambda: {
            "mic_name": saved_mic, "output_name": saved_out})
        monkeypatch.setattr(server, "_input_index_for_name",
                            lambda n: self.inputs.get(n))
        monkeypatch.setattr(server, "_output_index_for_name",
                            lambda n: self.outputs.get(n))
        monkeypatch.setattr(server, "refresh_devices", rescan)
        monkeypatch.setattr(server, "fallback_output_device",
                            lambda: fallback)
        monkeypatch.setattr(server, "_resolve_client_for_meeting",
                            lambda s, a: {})
        monkeypatch.setattr(server.svc, "settings", None)
        monkeypatch.setattr(server.svc, "auto_record_skip_reason", None)
        monkeypatch.setattr(
            server, "_start_recording_sync",
            lambda req, missing_output="": self.starts.append(
                (req.mic_device_index, req.output_device_index,
                 req.conference_room_mode, missing_output)))

    def start(self):
        server._auto_record_start(_meeting())
        return self.starts[-1]


def test_a_headset_connected_after_launch_is_found(monkeypatch):
    d = _Devices(monkeypatch, inputs={}, outputs={},
                 after_rescan=[("Headset", 7)], saved_mic="Headset")
    assert d.start() == (7, 7, False, "")


def test_an_unplugged_speaker_falls_back_to_what_is_playing(monkeypatch):
    d = _Devices(monkeypatch, inputs={"Mic": 1}, outputs={},
                 fallback={"index": 9, "name": "Laptop speakers"})
    assert d.start() == (1, 9, False, "")


def test_with_nothing_to_fall_back_to_it_says_what_is_missing(monkeypatch):
    d = _Devices(monkeypatch, inputs={"Mic": 1}, outputs={})
    assert d.start() == (1, None, False, "Headset")


def test_conference_room_mode_is_still_the_users_choice(monkeypatch):
    d = _Devices(monkeypatch, inputs={"Mic": 1}, outputs={}, saved_out="")
    assert d.start() == (1, None, True, "")


def test_a_microphone_that_is_not_connected_can_be_retried(monkeypatch):
    d = _Devices(monkeypatch, inputs={}, outputs={"Headset": 2})
    with pytest.raises(RuntimeError, match="Mic.*not connected"):
        d.start()
    server._auto_record_start_failed({}, RuntimeError("your microphone "
                                                      "(Mic) is gone"))
    assert "your microphone (Mic) is gone" in \
        server.svc.auto_record_skip_reason


def test_the_window_is_told_which_meeting_is_recorded(monkeypatch):
    """By its start as well: two can have the same name."""
    d = _Devices(monkeypatch, inputs={"Mic": 1}, outputs={"Headset": 2})
    monkeypatch.setattr(server.svc, "auto_record_subject", None)
    monkeypatch.setattr(server.svc, "auto_record_start", None)
    d.start()
    meeting = {"subject": "Acme sync", "start": datetime(2026, 3, 2, 10),
               "end": datetime(2026, 3, 2, 11)}
    server._auto_record_start(meeting)
    [shown] = server._serialize_meetings([{**_meeting(), **meeting}])
    assert server.svc.auto_record_start == shown["start"]


# ── a failed run is not a finished one ──────────────────────────────

def _session(**kw):
    from models.session import Session
    s = Session(session_id="ABCD1234")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def test_a_recording_that_could_not_be_saved_does_not_end_green(monkeypatch):
    bad = _session(finalize_status="failed", finalize_error="disk full")
    monkeypatch.setattr(server.svc, "recording_svc", SimpleNamespace(
        stop_recording=lambda sid=None: bad,
        session_saved=lambda sid: None))
    monkeypatch.setattr(server.svc, "session_svc", SimpleNamespace(
        save=lambda s: None))
    server._stop_recording_sync()
    assert server.svc.pipeline.error() == "disk full"
    assert server.svc.is_processing is False


def test_there_is_nothing_to_auto_process_after_a_failed_save(monkeypatch):
    begun = []
    monkeypatch.setattr(server.svc, "settings", SimpleNamespace(
        auto_process_after_stop=True))
    monkeypatch.setattr(server, "_start_background_process", begun.append)
    server._maybe_auto_process(_session(finalize_status="failed"))
    assert begun == []
    ok = _session()
    server._maybe_auto_process(ok)
    assert begun == [ok]


def test_a_refused_process_request_does_not_end_green(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(server, "_AUTH_DISABLED", True)
    monkeypatch.setattr(server.svc, "settings",
                        SimpleNamespace(is_configured=True))
    monkeypatch.setattr(server.svc, "load_settings", lambda: None)
    monkeypatch.setattr(server.svc, "ensure_models_loaded", lambda: None)
    monkeypatch.setattr(server.svc, "session_svc", SimpleNamespace(
        load_full=lambda sid: None))
    res = TestClient(app).post("/sessions/ABCD1234/process")
    assert res.status_code == 404
    assert server.svc.pipeline.error() == "Session not found"


@pytest.mark.parametrize("stored,read", [(True, True), (False, False),
                                         (None, None)])
def test_whether_echo_cancellation_runs_survives_a_reload(stored, read):
    from models.session import Session
    data = _session(finalize_status="finalizing").to_dict()
    data["finalize_aec_requested"] = stored
    assert Session.from_dict(data).finalize_aec_requested is read


def test_the_wait_message_does_not_blame_echo_cancellation(monkeypatch):
    """On now, but not for the recording being waited on."""
    from fastapi import HTTPException
    monkeypatch.setattr(server.svc, "settings", SimpleNamespace(
        echo_cancellation_enabled=True))
    with pytest.raises(HTTPException) as e:
        server._raise_if_finalizing_dict({
            "session_id": "ABCD1234", "finalize_status": "finalizing",
            "finalize_aec_requested": False})
    assert "Echo cancellation" not in e.value.detail
