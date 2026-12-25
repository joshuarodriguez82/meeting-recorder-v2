"""File names and paths that arrive as data: a session id in a URL, and
everything a session file says about other files.

Session files are synced between machines, so what they name is not this
app's own word for it. Each test here has a file that must survive, or
must not be opened, sent or served.
"""

from __future__ import annotations

import asyncio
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


@pytest.mark.parametrize("bad", BAD_IDS)
def test_the_state_of_items_is_not_kept_under_another_id(library, bad):
    """Checked where the file name is made, for callers other than the
    API, which checks the id itself."""
    before = library.everything()
    items = ItemStatusService(library.svc)
    with pytest.raises(ValueError):
        items.set_follow_up(bad, "0" * 40, True)
    with pytest.raises(ValueError):
        items.get(bad)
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


def _names(library, path, sid="AAAA1111", **fields):
    """The session as the app has it once its file names ``path``."""
    _session(library.recordings, sid, audio_path=path, **fields)
    return library.svc.load_full(sid)


@pytest.mark.parametrize("where", ["private.wav", "recordings/config.env"])
def test_a_file_that_is_not_a_recording_is_not_opened(library, tmp_path, where):
    """At launch the app picks up meetings whose processing was cut
    short. One synced session file was enough to have any audio file on
    the computer transcribed and sent to the AI provider."""
    target = tmp_path / where
    target.write_bytes(b"x" * 4096)
    session = _names(library, str(target))
    assert session.audio_path is None

    # Said plainly, and not lost when the session is saved.
    from services.recording_service import RecordingService
    recorder = RecordingService.__new__(RecordingService)
    recorder._session = None
    with pytest.raises(RuntimeError, match="outside the recordings folder"):
        asyncio.run(recorder.process_session(session))
    library.svc.save(session)
    assert library.svc.load("AAAA1111")["audio_path"] == str(target)


def test_a_link_out_of_the_recordings_is_not_opened(library, tmp_path):
    private = tmp_path / "private.wav"
    private.write_bytes(b"RIFF")
    link = library.recordings / "session_AAAA1111.wav"
    link.symlink_to(private)
    assert _names(library, str(link)).audio_path is None


@pytest.mark.parametrize("path", [7, ["a"], "a\x00b.wav", "~nobody-here/x.wav"])
def test_what_is_not_a_path_does_not_stop_a_session_from_loading(library, path):
    session = _names(library, path, summary="Done")
    assert session.summary == "Done"


def test_a_recording_here_and_one_that_is_gone_keep_their_path(library):
    here = library.archive / "session_AAAA1111.wav"
    here.write_bytes(b"RIFF")
    assert _names(library, str(here)).audio_path == str(here)
    elsewhere = "C:\\Recordings\\session_AAAA1111.wav"
    assert _names(library, elsewhere).audio_path == elsewhere


def test_the_recordings_folder_in_other_letter_case_is_the_same(
        library, monkeypatch, tmp_path):
    """macOS and Windows ignore the case of a folder's name. A second
    name for the folder stands in for that here."""
    from utils import paths
    other = tmp_path / "RECORDINGS"
    if not other.exists():
        other.mkdir()
        real = paths._identity
        monkeypatch.setattr(paths, "_identity", lambda p: real(
            library.recordings if p == other else p))
    wav = other / "session_AAAA1111.wav"
    wav.write_bytes(b"RIFF")
    assert _names(library, str(wav)).audio_path == str(wav)


def test_a_session_is_the_one_its_file_is_named_after(library):
    """With another meeting's id inside, saving this one overwrote it."""
    other = library.recordings / "session_BBBB2222.json"
    before = other.read_bytes()
    path = library.recordings / "session_AAAA1111.json"
    path.write_text(json.dumps({"session_id": "BBBB2222", "summary": "x"}))

    session = library.svc.load_full("AAAA1111")
    session.summary = "changed"
    library.svc.save(session)

    assert other.read_bytes() == before
    assert library.svc.load("AAAA1111")["summary"] == "changed"


@pytest.mark.parametrize("text", ["[]", "null", "7"])
def test_a_file_that_holds_no_session_is_reported_as_corrupt(library, text):
    (library.recordings / "session_AAAA1111.json").write_text(text)
    with pytest.raises(ValueError, match="Corrupt session file"):
        library.svc.load("AAAA1111")


def test_the_working_copy_stays_in_its_folder(tmp_path, monkeypatch):
    """It is deleted before and after use, whatever it is."""
    from utils import audio_utils
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(audio_utils, "_processing_temp_dir", lambda: scratch)
    song = tmp_path / "song.wav"
    song.write_bytes(b"x" * 4096)
    for use in (lambda: audio_utils.purge_processing_temp("../song"),
                lambda: audio_utils.copy_audio_to_local_for_processing(
                    str(song), "../song")):
        with pytest.raises(ValueError):
            use()
    assert song.read_bytes() == b"x" * 4096


@pytest.mark.parametrize("entry", [
    7, None, {"a": 1}, "a\x00b.png", "~nobody-here/x.png", "x" * 5000])
def test_one_unusable_picture_does_not_stop_the_summary(library, entry):
    mine = library.recordings / "slide.png"
    session = Session("AAAA1111")
    session.screenshots = [entry, str(mine)]
    assert server._session_images(session) == [str(mine)]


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


@pytest.mark.parametrize("name", ["Release 2.91", "St. Mary", "Acme Inc."])
def test_a_folder_with_a_dot_in_its_name_opens(library, opener, monkeypatch,
                                               name):
    from routers import system
    monkeypatch.setattr(system.sys, "platform", "darwin")
    folder = library.recordings / name
    folder.mkdir()
    assert opener.post(kind="path", path=str(folder)).status_code == 200
    assert opener.opened == [["/usr/bin/open", str(folder)]]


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
                     display_name="Weekly sync",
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


def test_clean_up_leaves_other_audio_in_a_clients_folder(old_session):
    """That folder is named in a synced file too. Set to somebody's music
    folder, it made every song there one to delete."""
    song = old_session.client / "song.mp3"
    assert old_session.clean(old_session.recordings / "session_AAAA1110.wav",
                             copies=[song]) == 1
    assert song.exists()


@pytest.mark.parametrize("kind", ["_recording", "_loopback"])
def test_clean_up_leaves_a_recording_that_is_being_made(old_session, kind):
    theirs = old_session.recordings / f"{kind}_BBBB2222.wav"
    assert old_session.clean(theirs) == 0
    assert theirs.exists()


def test_clean_up_leaves_another_meetings_recording(old_session):
    """The old session is done; the one whose recording it names has not
    been transcribed."""
    waiting = old_session.recordings / "session_BBBB2222.wav"
    _session(old_session.recordings, "BBBB2222", audio_path=str(waiting),
             started_at=datetime.datetime.now().isoformat())
    assert old_session.clean(waiting) == 0
    assert waiting.exists()


def test_clean_up_knows_a_home_relative_client_folder(
        old_session, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    copy = old_session.client / "Weekly sync.wav"
    copy.write_bytes(b"x")
    _session(old_session.recordings, "AAAA1110", segments=[{}],
             display_name="Weekly sync", started_at="2025-01-01T09:00:00", exported_audio_paths=[str(copy)])
    done = retention_service.cleanup(str(old_session.recordings),
                                     client_export_dirs=["~/drive/Acme"])
    assert done["deleted_count"] == 1 and not copy.exists()


def test_an_absolute_path_reaches_the_opener(library, opener, monkeypatch):
    """A folder setting starting with a dash would be read as an option."""
    monkeypatch.chdir(library.recordings)
    monkeypatch.setattr(server.svc.settings, "recordings_dir", "-n")
    assert opener.post(kind="recordings").status_code == 200
    assert os.path.isabs(opener.opened[0][-1])


# ── audio left behind, moved, or on another computer ─────────────────

def _load(recordings, session_id):
    from services.session_service import SessionService
    return SessionService(str(recordings)).load_full(session_id)


def test_a_recording_in_the_previous_folder_is_still_used(tmp_path):
    recordings, before = tmp_path / "recordings", tmp_path / "before"
    recordings.mkdir()
    before.mkdir()
    own, other = before / "session_AAAA1110.wav", before / "session_BBBB2222.wav"
    for wav in (own, other):
        wav.write_bytes(b"x")
    _session(recordings, "AAAA1110", audio_path=str(own))
    assert _load(recordings, "AAAA1110").audio_path == str(own)
    _session(recordings, "AAAA1110", audio_path=str(other))
    assert _load(recordings, "AAAA1110").audio_path is None


def test_a_file_moved_into_the_recordings_folder_is_found(tmp_path):
    """What the message about a file outside it says to do."""
    recordings, outside = tmp_path / "recordings", tmp_path / "talk.m4a"
    recordings.mkdir()
    outside.write_bytes(b"x")
    _session(recordings, "AAAA1110", audio_path=str(outside))
    assert _load(recordings, "AAAA1110").audio_path is None
    (recordings / "talk.m4a").write_bytes(b"x")
    assert _load(recordings, "AAAA1110").audio_path == str(recordings / "talk.m4a")


@pytest.mark.parametrize("bad", [5, ["x"], {"a": 1}, True])
def test_one_odd_session_does_not_empty_the_list(tmp_path, bad):
    from services.session_service import SessionService
    _session(tmp_path, "AAAA1110", audio_path=bad)
    _session(tmp_path, "BBBB2222")
    rows = SessionService(str(tmp_path)).list_sessions()
    assert {r["session_id"] for r in rows} == {"AAAA1110", "BBBB2222"}


def test_a_path_on_an_unknown_windows_host_is_not_looked_at(
        tmp_path, monkeypatch):
    """Windows signs in to the host as the user just to look."""
    from services import session_service
    from utils import paths
    monkeypatch.setattr(paths, "_WINDOWS", True)
    share = r"\\evil.example\share\session_AAAA1110.wav"
    looked_at = []
    real = session_service.Path.exists
    monkeypatch.setattr(session_service.Path, "exists", lambda self: (
        looked_at.append(str(self)), real(self))[1])
    _session(tmp_path, "AAAA1110", audio_path=share)
    service = session_service.SessionService(str(tmp_path))
    assert service.load_full("AAAA1110").audio_path is None
    assert service.list_sessions()[0]["audio_exists"] is False
    assert not [p for p in looked_at if "evil" in p]
    nas = r"\\nas\Meetings"
    for path, unknown in ((nas + r"\session_A.wav", False),
                          ("//NAS/meetings/a.wav", False),
                          (r"\\nas\MeetingsOther\a.wav", True),
                          (share, True), (r"C:\a.wav", False)):
        assert paths.on_unknown_host(path, [nas]) is unknown, path
