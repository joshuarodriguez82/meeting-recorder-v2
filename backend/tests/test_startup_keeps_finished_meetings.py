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
