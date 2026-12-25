"""
What starting the app does to sessions whose audio is gone.

The audio clean-up removes the sound of a finished meeting after some
days and keeps its transcript and summary. Two weeks after that file was
last written, the next start took it for the stub of a failed recording
and deleted it with everything beside it.
"""

import json
import os
import time
from types import SimpleNamespace

import pytest

from test_boot_smoke import isolated_server  # noqa: F401  (fixture)

DAY = 86400


def _session(folder, session_id, days_old, **content):
    path = folder / f"session_{session_id}.json"
    path.write_text(json.dumps({
        "session_id": session_id,
        "display_name": "Rollout",
        "started_at": "2026-10-15T14:00:00",
        "ended_at": "2026-10-15T14:30:00",
        "audio_path": str(folder / f"session_{session_id}.wav"),
        "segments": [], "summary": None, "notes": "",
        **content,
    }), encoding="utf-8")
    then = time.time() - days_old * DAY
    os.utime(path, (then, then))
    return path


def _start(server):
    """Start and stop the app, and wait for its look at old sessions."""
    from fastapi.testclient import TestClient
    looked = []
    scan = server._scan_ghost_sessions

    def watched(folder):
        found = scan(folder)
        looked.append(found)
        return found

    services = server.Services()
    services.load_settings()
    before = server.svc
    server.svc = services
    server._scan_ghost_sessions = watched
    try:
        with TestClient(server.app):
            deadline = time.monotonic() + 30
            while not looked and time.monotonic() < deadline:
                time.sleep(0.05)
        assert looked, "the app never looked for old sessions"
    finally:
        server.svc = before
        server._scan_ghost_sessions = scan


def test_a_finished_meeting_outlives_its_audio(isolated_server, tmp_path):  # noqa: F811
    recordings = tmp_path / "recordings"
    meeting = _session(
        recordings, "AAAA1111", 60,
        segments=[{"start": 0.0, "end": 2.0, "text": "Hello.",
                   "speaker_id": "SPEAKER_00"}],
        summary="The rollout moves to March.")
    commitments = recordings / "session_AAAA1111.commitments.json"
    commitments.write_text("[]", encoding="utf-8")
    stub = _session(recordings, "BBBB2222", 60)
    recent_stub = _session(recordings, "CCCC3333", 3)

    _start(isolated_server)

    deadline = time.monotonic() + 10
    while stub.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not stub.exists(), "an old, empty session is still cleared"
    assert recent_stub.exists()
    assert commitments.exists()
    kept = json.loads(meeting.read_text(encoding="utf-8"))
    assert kept["summary"] == "The rollout moves to March."
    assert kept["segments"][0]["text"] == "Hello."


def test_it_looks_for_old_sessions_after_recovering_recordings(
        isolated_server, tmp_path, monkeypatch):  # noqa: F811
    """Recovery writes the audio of a session that was empty until then.
    Looked at side by side, the session was still empty, and it went with
    the audio: more than half of the starts in one measurement."""
    order = []
    recordings = tmp_path / "recordings"
    recovering = _session(recordings, "BBBB2222", 60)
    recover = isolated_server.recover_orphans

    def slow_recovery(*args, **kwargs):
        time.sleep(0.5)
        recovering.with_suffix(".wav").write_bytes(b"\x00" * 4096)
        order.append("recovered")
        return recover(*args, **kwargs)

    scan = isolated_server._scan_ghost_sessions
    monkeypatch.setattr(isolated_server, "recover_orphans", slow_recovery)
    monkeypatch.setattr(isolated_server, "_scan_ghost_sessions",
                        lambda folder: order.append("looked") or scan(folder))
    _start(isolated_server)

    assert order == ["recovered", "looked"]
    assert recovering.exists() and recovering.with_suffix(".wav").exists()


@pytest.fixture
def client(isolated_server, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    services = isolated_server.Services()
    services.load_settings()
    monkeypatch.setattr(isolated_server, "svc", services)
    return TestClient(isolated_server.app, raise_server_exceptions=False)


@pytest.mark.parametrize("ask", [
    {"min_age_days": 0}, {"session_ids": ["AAAA1111", "BBBB2222"]}])
def test_the_button_in_settings_keeps_finished_meetings_too(
        client, tmp_path, ask):
    recordings = tmp_path / "recordings"
    meeting = _session(recordings, "AAAA1111", 60, summary="Done.")
    stub = _session(recordings, "BBBB2222", 0)

    listed = client.get("/ghost-sessions").json()
    assert [item["session_id"] for item in listed["items"]] == ["BBBB2222"]
    reply = client.request("DELETE", "/ghost-sessions", json=ask).json()

    assert reply == {"deleted": ["BBBB2222"], "errors": []}
    assert meeting.exists() and not stub.exists()


def test_the_button_leaves_a_recording_that_is_starting(
        client, tmp_path, isolated_server, monkeypatch):  # noqa: F811
    """Its session file is there before the microphone is open."""
    starting = _session(tmp_path / "recordings", "AAAA1111", 0)
    stub = _session(tmp_path / "recordings", "BBBB2222", 0)
    monkeypatch.setattr(isolated_server.svc, "recording_svc", SimpleNamespace(
        is_recording=True, current_session=SimpleNamespace(
            session_id="AAAA1111")))
    reply = client.request(
        "DELETE", "/ghost-sessions", json={"min_age_days": 0}).json()
    assert reply == {"deleted": ["BBBB2222"], "errors": []}
    assert starting.exists() and not stub.exists()


def test_the_button_says_what_it_kept(client, tmp_path, isolated_server,  # noqa: F811
                                      monkeypatch):
    """A recording that arrives between the list and the click."""
    stub = _session(tmp_path / "recordings", "BBBB2222", 0)
    scan = isolated_server._scan_ghost_sessions

    def then_it_syncs(folder):
        found = scan(folder)
        stub.with_suffix(".wav").write_bytes(b"\x00" * 4096)
        return found
    monkeypatch.setattr(isolated_server, "_scan_ghost_sessions", then_it_syncs)

    reply = client.request(
        "DELETE", "/ghost-sessions", json={"min_age_days": 0}).json()

    assert reply["deleted"] == []
    assert reply["errors"][0]["session_id"] == "BBBB2222"
    assert stub.exists() and stub.with_suffix(".wav").exists()
