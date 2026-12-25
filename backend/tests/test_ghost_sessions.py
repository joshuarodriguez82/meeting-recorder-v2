"""
v2.12.0 ghost-session cleanup. Stubs accumulate when the backend
crashes mid-recording or mid-finalize — v2.11.1's JSON-first write
left them behind by design (so the session row never vanished
post-crash), but over time they pile up. Field repro 2026-06-26: 69
ghosts on one machine.

These tests pin the contract of ``_scan_ghost_sessions``:
  - A session JSON with no audio on disk and nothing in it = ghost.
  - A session JSON whose audio_path file exists = NOT a ghost.
  - A session with a transcript, a summary, notes or anything else in
    it = NOT a ghost, whether or not its audio is still there. The audio
    clean-up removes the sound of finished meetings and keeps the rest.
  - Sidecar files (commitments.json, item_status.json) don't get
    scanned as sessions.
  - Output sorted oldest-first so a UI picker can lead with worst.
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

# Import via direct path manipulation — server.py imports a lot of
# heavy ML and we only want the one helper. Re-import via importlib
# from a stripped namespace to avoid the heavy imports cascade.
import importlib.util
import sys

from services import ghost_sessions
from services.ghost_sessions import Files, clear, is_stub


def _load_scan_helper():
    """Load `_scan_ghost_sessions` from server.py without booting the
    full FastAPI app. We monkey-patch a couple of import names that
    server.py touches at module level."""
    # Pre-create stubs for the heavy modules server.py imports at
    # top-level so the module loads. We don't call any of them.
    src = Path(__file__).resolve().parents[1] / "server.py"
    code = src.read_text(encoding="utf-8")
    # Extract just _scan_ghost_sessions via AST so the test stays
    # independent of server.py's import surface.
    import ast
    tree = ast.parse(code)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_scan_ghost_sessions":
            mod = ast.Module(body=[node], type_ignores=[])
            ns = {
                "Path": Path,
                "datetime": datetime,
                "json": json,
                "is_stub": is_stub,
                "Files": Files,
            }
            exec(compile(mod, str(src), "exec"), ns)
            return ns["_scan_ghost_sessions"]
    raise RuntimeError("Could not find _scan_ghost_sessions in server.py")


_scan_ghost_sessions = _load_scan_helper()


def _write_session_json(path: Path, session_id: str, audio_path: str, display_name: str = "") -> None:
    path.write_text(json.dumps({
        "session_id": session_id,
        "display_name": display_name,
        "started_at": "2026-06-26T10:00:00",
        "ended_at": "2026-06-26T10:30:00",
        "audio_path": audio_path,
        "speakers": {},
        "segments": [],
        "screenshots": [],
        "client": "",
        "project": "",
        "notes": "",
        "attendees": [],
    }), encoding="utf-8")


def test_real_session_with_audio_is_not_a_ghost(recordings_dir: Path):
    audio = recordings_dir / "session_alive1.wav"
    audio.write_bytes(b"\x00" * 2048)
    _write_session_json(
        recordings_dir / "session_alive1.json",
        "alive1", str(audio), display_name="Real meeting",
    )

    ghosts = _scan_ghost_sessions(str(recordings_dir))
    assert ghosts == []


def test_session_with_missing_audio_is_a_ghost(recordings_dir: Path):
    _write_session_json(
        recordings_dir / "session_ghost1.json",
        "ghost1", str(recordings_dir / "session_ghost1.wav"),  # does not exist
        display_name="Crashed mid-recording",
    )

    ghosts = _scan_ghost_sessions(str(recordings_dir))
    assert len(ghosts) == 1
    g = ghosts[0]
    assert g["session_id"] == "ghost1"
    assert g["display_name"] == "Crashed mid-recording"
    assert g["audio_path"].endswith("session_ghost1.wav")
    assert g["age_days"] >= 0


def test_scan_skips_sidecar_files(recordings_dir: Path):
    """session_<id>.commitments.json and similar dotted-stem sidecars
    must NOT be enumerated as sessions — they fail json parsing as
    Session shapes AND lack audio_path. A previous regression made
    them show as ghosts and the UI tried to delete real commitment
    sidecars."""
    audio = recordings_dir / "session_alive2.wav"
    audio.write_bytes(b"\x00" * 2048)
    _write_session_json(
        recordings_dir / "session_alive2.json",
        "alive2", str(audio),
    )
    # Sidecars share the session_*.json glob
    (recordings_dir / "session_alive2.commitments.json").write_text("[]")
    (recordings_dir / "session_alive2.item_status.json").write_text("{}")

    ghosts = _scan_ghost_sessions(str(recordings_dir))
    assert ghosts == []  # alive2 has audio; sidecars are skipped


def test_scan_sorted_oldest_first(recordings_dir: Path, tmp_path: Path):
    """When the UI lists ghost sessions for cleanup, leading with the
    oldest is the right default — those are the ones least likely to
    have a recovery path. The scan must sort by age_days desc."""
    import os, time
    young = recordings_dir / "session_young.json"
    old = recordings_dir / "session_old.json"
    _write_session_json(young, "young", str(recordings_dir / "session_young.wav"))
    _write_session_json(old,   "old",   str(recordings_dir / "session_old.wav"))

    # Back-date the "old" stub's mtime by 30 days.
    thirty_days_ago = time.time() - 30 * 86400
    os.utime(old, (thirty_days_ago, thirty_days_ago))

    ghosts = _scan_ghost_sessions(str(recordings_dir))
    ids = [g["session_id"] for g in ghosts]
    # Old appears first.
    assert ids == ["old", "young"]
    assert ghosts[0]["age_days"] >= 29  # ~30 days; allow for rounding


def test_unreadable_json_is_skipped(recordings_dir: Path):
    """A genuinely-corrupt session JSON (truncated mid-write, BOM-
    issues, etc.) should not crash the scan. Retention's cleanup
    pass handles those; we just want to not blow up here."""
    (recordings_dir / "session_corrupt.json").write_text("{ not valid json")

    ghosts = _scan_ghost_sessions(str(recordings_dir))
    assert ghosts == []


def _add(path: Path, **fields) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(fields)
    path.write_text(json.dumps(data), encoding="utf-8")


# One of each kind of thing a session can hold. A recording can be cut
# short, or a pass can fail, so any one of them alone has to be enough.
CONTENT = {
    "segments": [{"start": 0.0, "end": 2.0, "text": "Hello.",
                  "speaker_id": "SPEAKER_00"}],
    "summary": "The rollout moves to March.",
    "notes": "Ask about the rollout date.",
    "action_items": "- Send the plan",
    "decisions": "- Rollout in March",
    "requirements": "- Single sign-on",
    "screenshots": ["screenshots/AAAA1111/001.png"],
    "live_recap": {"text": "So far: the rollout."},
    "copilot_board": [{"text": "Rollout date?"}],
    "copilot_qa": [{"question": "When?", "answer": "March."}],
    "exported_audio_paths": ["/exports/Acme/Rollout.wav"],
    "imported_from": "rollout.vtt",
    "audio_actual_duration_s": 1830.1,
    "a_field_added_later": {"text": "anything"},
}


@pytest.mark.parametrize("field", sorted(CONTENT))
def test_a_session_with_anything_in_it_is_not_a_ghost(
        recordings_dir: Path, field: str):
    path = recordings_dir / "session_AAAA1111.json"
    _write_session_json(
        path, "AAAA1111", str(recordings_dir / "session_AAAA1111.wav"))
    assert _scan_ghost_sessions(str(recordings_dir)), "a stub to begin with"

    _add(path, **{field: CONTENT[field]})

    assert _scan_ghost_sessions(str(recordings_dir)) == []


def test_what_a_failed_recording_leaves_is_still_a_ghost(recordings_dir: Path):
    """Who and when, and why it failed, are not content: these are the
    stubs the clean-up is for."""
    path = recordings_dir / "session_AAAA1111.json"
    _write_session_json(
        path, "AAAA1111", str(recordings_dir / "session_AAAA1111.wav"),
        display_name="Rollout")
    _add(path, client="Acme", project="Rollout", client_source="auto",
         template="General", attendees=["Jane Doe"], organizer="Jane Doe",
         finalize_status="failed", finalize_error="no audio",
         processing_error="The recording could not be finished.")

    assert [g["session_id"] for g in
            _scan_ghost_sessions(str(recordings_dir))] == ["AAAA1111"]


def test_every_field_of_a_new_session_is_known_or_counts_as_content(
        recordings_dir: Path):
    """A session as the app first writes it, with nothing recorded, is a
    stub. One field with a default value that counted as content would
    keep every stub for good."""
    from models.session import Session
    data = Session("AAAA1111").to_dict()
    data["audio_path"] = str(recordings_dir / "session_AAAA1111.wav")
    assert is_stub(data, recordings_dir / "session_AAAA1111.json",
                   Files(recordings_dir))


def test_a_sync_conflict_copy_does_not_name_the_original(recordings_dir: Path):
    """The copy has the original's id inside. Listing it under that id had
    the clean-up delete the original and its audio."""
    audio = recordings_dir / "session_AAAA1111.wav"
    audio.write_bytes(b"\x00" * 2048)
    _write_session_json(
        recordings_dir / "session_AAAA1111.json", "AAAA1111", str(audio))
    _write_session_json(
        recordings_dir / "session_AAAA1111-LAPTOP.json", "AAAA1111",
        "/another/machine/session_AAAA1111.wav")

    assert _scan_ghost_sessions(str(recordings_dir)) == []


def test_audio_here_under_another_machines_path_is_not_missing(
        recordings_dir: Path):
    (recordings_dir / "session_AAAA1111.wav").write_bytes(b"\x00" * 2048)
    _write_session_json(
        recordings_dir / "session_AAAA1111.json", "AAAA1111",
        "/another/machine/session_AAAA1111.wav")

    assert _scan_ghost_sessions(str(recordings_dir)) == []


@pytest.mark.parametrize("contents", ["[]", "3", "null", '"text"'])
def test_a_session_file_that_is_not_a_session_is_skipped(
        recordings_dir: Path, contents: str):
    (recordings_dir / "session_AAAA1111.json").write_text(contents)
    assert _scan_ghost_sessions(str(recordings_dir)) == []


@pytest.mark.parametrize("audio_path", [
    "/another/machine/session_AAAA1111.wav",
    "C:\\Recordings\\session_AAAA1111.wav"])
def test_a_session_recorded_into_another_folder_is_not_a_ghost(
        recordings_dir: Path, audio_path: str):
    """Its audio may still be on its way from the other computer."""
    _write_session_json(
        recordings_dir / "session_AAAA1111.json", "AAAA1111", audio_path)
    assert _scan_ghost_sessions(str(recordings_dir)) == []


@pytest.fixture
def stub(recordings_dir: Path) -> Path:
    path = recordings_dir / "session_AAAA1111.json"
    _write_session_json(
        path, "AAAA1111", str(recordings_dir / "session_AAAA1111.wav"))
    return path


@pytest.fixture
def capture_dir(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "capture"
    folder.mkdir()
    monkeypatch.setattr(ghost_sessions, "_local_capture_dir", lambda: folder)
    return folder


@pytest.mark.parametrize("name", [
    "_recording_AAAA1111.wav", "_loopback_AAAA1111.wav"])
@pytest.mark.parametrize("where", ["capture_dir", "recordings_dir"])
def test_a_recording_running_or_not_yet_recovered_is_kept(
        request, stub: Path, capture_dir: Path, name: str, where: str):
    """The raw capture is all there is of it, and recovery needs the
    session file for the title, the client and who was there."""
    folder = request.getfixturevalue(where)
    (folder / name).write_bytes(b"\x00" * 2048)
    assert _scan_ghost_sessions(str(stub.parent)) == []
    assert not clear(stub) and stub.exists()


@pytest.mark.parametrize("name, contents", [
    ("session_AAAA1111.m4a", "sound"),
    ("session_AAAA1111.commitments.json", '[{"description": "Send it"}]'),
    ("session_AAAA1111.sync-conflict-20261216.json", '{"summary": "Done"}'),
    ("session_AAAA1111.item_status.json", "{ cut off"),
    ("session_AAAA1111.embeddings.npz", "x")])
def test_a_file_beside_it_with_something_in_it_keeps_a_session(
        stub: Path, name: str, contents: str):
    beside = stub.parent / name
    beside.write_text(contents, encoding="utf-8")
    assert _scan_ghost_sessions(str(stub.parent)) == []
    assert not clear(stub) and stub.exists() and beside.exists()


def test_clearing_a_stub_takes_its_log_and_nothing_of_another(stub: Path):
    folder = stub.parent
    own = [folder / "session_AAAA1111.log",
           folder / "session_AAAA1111.commitments.json"]
    own[0].write_text("[start] ...", encoding="utf-8")
    own[1].write_text("[]", encoding="utf-8")
    others = [folder / "session_AAAA11112.json", folder / "notes.txt"]
    for other in others:
        other.write_text("{}", encoding="utf-8")
    assert clear(stub)
    assert sorted(folder.iterdir()) == sorted(others)


def test_what_came_back_since_the_list_was_made_is_kept(stub: Path):
    assert _scan_ghost_sessions(str(stub.parent)), "listed first"
    audio = stub.with_suffix(".wav")
    audio.write_bytes(b"\x00" * 2048)
    assert not clear(stub)
    assert stub.exists() and audio.exists()


def test_clearing_what_is_gone_or_unreadable_does_nothing(recordings_dir: Path):
    broken = recordings_dir / "session_AAAA1111.json"
    assert not clear(broken)
    broken.write_text("{ cut off", encoding="utf-8")
    assert not clear(broken) and broken.exists()


def test_the_folders_are_listed_once_however_many_stubs(
        recordings_dir: Path, capture_dir: Path, monkeypatch):
    """Settings waits for this list. Listed again for each of 69 stubs, a
    synced folder took 14 seconds."""
    for i in range(20):
        _write_session_json(
            recordings_dir / f"session_{i:08}.json", f"{i:08}",
            str(recordings_dir / f"session_{i:08}.wav"))
    listed = []
    iterdir = Path.iterdir
    monkeypatch.setattr(
        Path, "iterdir", lambda self: listed.append(self) or iterdir(self))
    assert len(_scan_ghost_sessions(str(recordings_dir))) == 20
    assert sorted(listed) == sorted([recordings_dir, capture_dir])


def test_a_recording_that_arrives_while_it_is_cleared_stays(
        stub: Path, monkeypatch):
    audio = stub.with_suffix(".wav")
    decide = ghost_sessions.is_stub

    def then_it_syncs(*args):
        decision = decide(*args)
        audio.write_bytes(b"\x00" * 2048)
        return decision
    monkeypatch.setattr(ghost_sessions, "is_stub", then_it_syncs)
    clear(stub)
    assert audio.exists()
