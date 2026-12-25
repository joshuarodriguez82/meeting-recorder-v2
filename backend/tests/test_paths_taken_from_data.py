"""File names and paths that arrive as data: a session id in a URL, and
everything a session file says about other files.

Session files are synced between machines, so what they name is not this
app's own word for it. Each test here has a file that must survive, or
must not be opened, sent or served.
"""

from __future__ import annotations

import datetime
import json
import os
from types import SimpleNamespace

import pytest

from _app_import import import_app

import_app()
import server  # noqa: E402
from core import transcript_import  # noqa: E402
from models.session import Session  # noqa: E402
from services import retention_service  # noqa: E402
from services.item_status_service import ItemStatusService  # noqa: E402
from services.session_service import SessionService  # noqa: E402

BAD_IDS = ["*", "?" * 8, "[A-Z]*", "..", "../x", "..\\..\\x", "a/b", "",
           "A" * 65, "AB CD", "ABCD\n", "ABCD1234.json", "C:x", None, 7]


def _session(folder, sid, **fields):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"session_{sid}.json"
    path.write_text(json.dumps({"session_id": sid, **fields}),
                    encoding="utf-8")
    return path


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Two sessions here and two in the archive, behind the real app."""
    from fastapi.testclient import TestClient
    recordings, archive = tmp_path / "recordings", tmp_path / "archive"
    files = [_session(recordings, "AAAA1111"), _session(recordings, "BBBB2222"),
             _session(archive, "CCCC3333"), _session(archive / "y", "DDDD4444")]
    sessions = SessionService(str(recordings), extra_dirs=[str(archive)],
                              index_db_path=str(tmp_path / "index.db"))
    monkeypatch.setattr(server, "_AUTH_DISABLED", True)
    monkeypatch.setattr(server.svc, "load_settings", lambda: server.svc.settings)
    monkeypatch.setattr(server.svc, "settings",
                        SimpleNamespace(recordings_dir=str(recordings)))
    monkeypatch.setattr(server.svc, "session_svc", sessions)
    monkeypatch.setattr(server.svc, "item_status_svc",
                        ItemStatusService(sessions))
    return SimpleNamespace(
        files=files, recordings=recordings, archive=archive, svc=sessions,
        client=TestClient(server.app, raise_server_exceptions=False),
        everything=lambda: sorted(p for p in tmp_path.rglob("*") if p.is_file()))


# ── session ids ──────────────────────────────────────────────────────

def test_ids_this_app_makes_are_accepted():
    from utils.session_ids import is_session_id
    assert all(map(is_session_id, ["1A2B3C4D", "S1", "live-01", "a_b"]))


@pytest.mark.parametrize("bad", BAD_IDS)
def test_nothing_is_found_or_deleted_for_another_id(library, bad):
    before = library.everything()
    assert library.svc._resolve_json_candidates(bad) == []
    with pytest.raises(ValueError):
        library.svc.delete(bad)
    assert library.everything() == before


@pytest.mark.parametrize("bad", ["*", "%2A", "%3F%3F%3F%3F%3F%3F%3F%3F",
                                 "..%5C..%5Cx", "session%20x"])
def test_the_api_answers_404_and_touches_nothing(library, bad):
    before = library.everything()
    item = {"type": "follow_up", "item_hash": "0" * 40, "done": True}
    for method, path, body in (
            ("GET", "", None), ("DELETE", "", None), ("GET", "/audio", None),
            ("PATCH", "/item-status", item)):
        reply = library.client.request(
            method, f"/sessions/{bad}{path}", json=body)
        assert reply.status_code == 404, (method, path)
        assert reply.json()["detail"] == "Session not found"
    assert library.everything() == before


def test_real_ids_still_work(library):
    assert library.client.get("/sessions/CCCC3333").status_code == 200
    assert library.client.patch(
        "/sessions/AAAA1111/item-status",
        json={"type": "follow_up", "item_hash": "0" * 40, "done": True},
    ).status_code == 200
    assert library.client.delete("/sessions/DDDD4444").status_code == 200
    assert not library.files[3].exists()
    assert all(f.exists() for f in library.files[:3])


def test_a_session_file_cannot_save_or_list_itself_elsewhere(library):
    with pytest.raises(ValueError):
        library.svc.save(Session("../escaped"))
    path = library.recordings / "session_EEEE5555.json"
    path.write_text(json.dumps({"session_id": "../../x"}), encoding="utf-8")
    listed = {s["session_id"] for s in library.svc.list_sessions()}
    assert listed == {"AAAA1111", "BBBB2222", "CCCC3333", "DDDD4444"}


def test_a_ghost_named_star_does_not_take_the_library_with_it(library):
    """Clearing a ghost deletes session_<id>.* in the recordings folder,
    and old ghosts are cleared at startup without being asked."""
    gone = str(library.recordings / "gone.wav")
    (library.recordings / "session_x.json").write_text(json.dumps(
        {"session_id": "*", "audio_path": gone}), encoding="utf-8")
    _session(library.recordings, "FFFF6666", audio_path=gone)
    found = server._scan_ghost_sessions(str(library.recordings))
    assert [g["session_id"] for g in found] == ["FFFF6666"]


# ── what a session file says about other files ───────────────────────

@pytest.mark.parametrize("name", ["config.env", "session_AAAA1111.json",
                                  "folder.wav"])
def test_only_sound_is_served_as_the_audio(library, name):
    target = library.recordings / name
    if name == "folder.wav":
        target.mkdir()
    elif not target.exists():
        target.write_text("ANTHROPIC_API_KEY=sample")
    _session(library.recordings, "BBBB2222", audio_path=str(target))
    assert library.client.get("/sessions/BBBB2222/audio").status_code == 404


def test_the_recording_is_still_served(library):
    wav = library.recordings / "session_BBBB2222.wav"
    wav.write_bytes(b"RIFF")
    _session(library.recordings, "BBBB2222", audio_path=str(wav))
    reply = library.client.get("/sessions/BBBB2222/audio")
    assert reply.status_code == 200 and reply.content == b"RIFF"


def test_only_pictures_from_the_recordings_are_sent_to_the_ai(library, tmp_path):
    private = tmp_path / "private.png"
    private.write_bytes(b"\x89PNG")
    mine = library.archive / "screenshots" / "slide.png"
    session = Session("AAAA1111")
    session.screenshots = [str(private), str(mine)]
    assert server._session_images(session) == [str(mine)]


def test_every_ai_call_uses_the_checked_pictures():
    from pathlib import Path
    backend = Path(server.__file__).parent
    for file in [backend / "server.py", *(backend / "routers").glob("*.py")]:
        for line in file.read_text(encoding="utf-8").splitlines():
            if "image_paths=" in line or "images = " in line:
                assert "session.screenshots" not in line, (file.name, line)


def test_a_huge_transcript_is_refused_before_it_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr(transcript_import, "MAX_TEXT_BYTES", 100)
    cue = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Jane Doe>Hello\n"
    small, big = tmp_path / "a.vtt", tmp_path / "b.vtt"
    small.write_text(cue)
    big.write_text(cue + "\n" * 100)
    assert transcript_import.read_transcript(small)[0].text == "Hello"
    with pytest.raises(transcript_import.TranscriptError, match="too large"):
        transcript_import.read_transcript(big)


# ── opening a folder ─────────────────────────────────────────────────

@pytest.fixture
def opener(library, monkeypatch, tmp_path):
    from routers import system
    opened = []
    monkeypatch.setattr(system.subprocess, "Popen",
                        lambda argv, **kw: opened.append(argv))
    monkeypatch.setattr(system.os, "startfile",
                        lambda p: opened.append([p]), raising=False)
    folders = {"Acme": tmp_path / "Acme"}
    monkeypatch.setattr(server.svc, "client_cfg_svc", SimpleNamespace(
        get=lambda name: SimpleNamespace(export_folder=str(folders[name])),
        get_all=lambda: {}))
    return SimpleNamespace(opened=opened, folders=folders, post=lambda **body:
                           library.client.post("/system/open-folder", json=body))


def test_a_file_is_never_opened(library, opener, tmp_path):
    """Opening one runs it."""
    script = library.recordings / "run.command"
    script.write_text("#!/bin/sh")
    opener.folders["Acme"] = script
    for body in ({"kind": "path", "path": str(script)},
                 {"kind": "client", "client": "Acme"}):
        reply = opener.post(**body)
        assert reply.status_code == 400
        assert reply.json()["detail"] == "That is not a folder"
    assert opener.opened == []


def test_folders_still_open(library, opener):
    assert opener.post(kind="recordings").status_code == 200
    assert opener.post(kind="client", client="Acme").status_code == 200
    assert opener.folders["Acme"].is_dir()
    assert [argv[-1] for argv in opener.opened] == [
        str(library.recordings), str(opener.folders["Acme"])]


def test_an_application_is_shown_and_not_started(library, opener, monkeypatch):
    """On macOS an application is a folder, and `open` starts it."""
    from routers import system
    monkeypatch.setattr(system.sys, "platform", "darwin")
    app = library.recordings / "Notes.app"
    app.mkdir()
    assert opener.post(kind="path", path=str(app)).status_code == 200
    assert opener.post(kind="recordings").status_code == 200
    assert opener.opened == [
        ["/usr/bin/open", "-R", str(app)],
        ["/usr/bin/open", str(library.recordings)]]


# ── what the audio clean-up may delete ───────────────────────────────

@pytest.fixture
def old_session(tmp_path):
    recordings = tmp_path / "recordings"
    client = tmp_path / "drive" / "Acme"
    elsewhere = tmp_path / "documents"
    for folder in (recordings, client, elsewhere):
        folder.mkdir(parents=True)
    long_ago = (datetime.datetime.now()
                - datetime.timedelta(days=400)).isoformat()

    def clean(*named, copies=()):
        for path in (*named, *copies):
            path.write_bytes(b"x" * 10)
        for i, path in enumerate(named):
            _session(recordings, f"AAAA111{i}", started_at=long_ago,
                     segments=[{}], audio_path=str(path),
                     exported_audio_paths=[str(c) for c in copies])
        return retention_service.cleanup(
            str(recordings), client_export_dirs=[str(client)])["deleted_count"]

    return SimpleNamespace(clean=clean, recordings=recordings, client=client,
                           elsewhere=elsewhere)


def test_clean_up_leaves_files_that_are_not_the_recorders(old_session):
    theirs = [old_session.elsewhere / "contract.docx",
              old_session.elsewhere / "album.wav",
              old_session.recordings / "config.env"]
    sneaky = old_session.recordings / ".." / "documents" / "band.wav"
    assert old_session.clean(*theirs, sneaky) == 0
    assert all(p.exists() for p in [*theirs, sneaky])


def test_clean_up_leaves_an_exported_copy_it_did_not_make(old_session):
    theirs = old_session.elsewhere / "album.mp3"
    assert old_session.clean(old_session.recordings / "session_AAAA1110.wav",
                             copies=[theirs]) == 1
    assert theirs.exists()


def test_one_unusable_path_does_not_stop_the_clean_up(old_session):
    wav = old_session.recordings / "session_AAAA1110.wav"
    _session(old_session.recordings, "AAAA0000", audio_path=["not a path"],
             exported_audio_paths=[None, 7, "a\x00b"])
    assert old_session.clean(wav) == 1
    assert not wav.exists()


def test_clean_up_still_removes_what_the_recorder_made(old_session):
    made = [old_session.recordings / "session_AAAA1110.wav",
            # The recordings folder this machine used before.
            old_session.elsewhere / "session_AAAA1111.wav"]
    copy = old_session.client / "Weekly sync.wav"
    assert old_session.clean(*made, copies=[copy]) == 3
    assert not any(p.exists() for p in [*made, copy])


def test_an_absolute_path_reaches_the_opener(library, opener, monkeypatch):
    """A folder setting starting with a dash would be read as an option."""
    monkeypatch.chdir(library.recordings)
    monkeypatch.setattr(server.svc.settings, "recordings_dir", "-n")
    assert opener.post(kind="recordings").status_code == 200
    assert os.path.isabs(opener.opened[0][-1])
