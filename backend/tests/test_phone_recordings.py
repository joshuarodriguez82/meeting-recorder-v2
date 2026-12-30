"""Meetings recorded on a phone: found, played, processed.

The Android companion, removed in December 2026, wrote session_<id>.json and
session_<id>.m4a into the synced folder, and only the bare file name into
``audio_path``. Such meetings can still be in a library. PHONE_JSON is what its
buildSessionJson() returned for a made-up meeting; the sound is a real AAC file.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

av = pytest.importorskip("av")
sf = pytest.importorskip("soundfile")

from _app_import import import_app  # noqa: E402

import_app()
import server  # noqa: E402
from services import recording_service, retention_service  # noqa: E402
from services.session_service import SessionService  # noqa: E402
from test_media_import import _make_video  # noqa: E402

PHONE_JSON = {
    "session_id": "A1B2C3D4",
    "display_name": "Site visit",
    "started_at": "2026-12-29T09:30:00",
    "ended_at": "2026-12-29T09:30:02",
    "audio_path": "session_A1B2C3D4.m4a",
    "speakers": {},
    "segments": [],
    "summary": None,
    "action_items": None,
    "requirements": None,
    "template": "General",
    "client": "Acme",
    "project": "Pilot",
    "attendees": [],
    "decisions": None,
    "notes": "",
    "exported_audio_paths": [],
}
SID = PHONE_JSON["session_id"]


def _sound(folder):
    folder.mkdir(parents=True, exist_ok=True)
    # Named .mp4 while it is made: that picks the container, which is
    # the one an .m4a has.
    made = _make_video(folder / "made.mp4", seconds=2.0, video=False)
    return made.rename(folder / f"session_{SID}.m4a")


def _session_file(folder, **changes):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"session_{SID}.json"
    path.write_text(json.dumps({**PHONE_JSON, **changes}), encoding="utf-8")
    return path


@pytest.fixture
def library(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    recordings, archive = tmp_path / "recordings", tmp_path / "archive"
    recordings.mkdir()
    archive.mkdir()
    sessions = SessionService(str(recordings), extra_dirs=[str(archive)],
                              index_db_path=str(tmp_path / "index.db"))
    monkeypatch.setattr(server, "_AUTH_DISABLED", True)
    monkeypatch.setattr(server.svc, "load_settings", lambda: server.svc.settings)
    monkeypatch.setattr(server.svc, "session_svc", sessions)
    return SimpleNamespace(
        recordings=recordings, archive=archive, svc=sessions,
        client=TestClient(server.app, raise_server_exceptions=False))


@pytest.mark.parametrize("where", ["recordings", "recordings/phone", "archive"])
def test_the_sound_beside_the_session_file_is_found(library, tmp_path, where):
    sound = _sound(tmp_path / where)
    _session_file(tmp_path / where)

    assert library.svc.load_full(SID).audio_path == str(sound)
    assert [s["audio_exists"] for s in library.svc.list_sessions()] == [True]
    reply = library.client.get(f"/sessions/{SID}/audio")
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "audio/mp4"
    assert reply.content == sound.read_bytes()


def test_another_computers_path_leads_to_the_file_beside_it(library):
    """A folder that two computers share holds the first one's path."""
    wav = library.recordings / f"session_{SID}.wav"
    wav.write_bytes(b"RIFF")
    _session_file(library.recordings,
                  audio_path=f"D:\\Recordings\\session_{SID}.wav")
    assert library.svc.load_full(SID).audio_path == str(wav)
    reply = library.client.get(f"/sessions/{SID}/audio")
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "audio/wav"


def test_the_phones_file_is_found_when_the_wav_is_elsewhere(library):
    """Processed on another computer: its WAV is in that one's folder."""
    sound = _sound(library.archive)
    _session_file(library.archive,
                  audio_path=f"D:\\Recordings\\session_{SID}.wav")
    assert library.svc.load_full(SID).audio_path == str(sound)
    assert [s["audio_exists"] for s in library.svc.list_sessions()] == [True]


def test_sound_that_syncs_after_the_session_file_is_noticed(library):
    _session_file(library.recordings)
    assert [s["audio_exists"] for s in library.svc.list_sessions()] == [False]
    _sound(library.recordings)
    assert [s["audio_exists"] for s in library.svc.list_sessions()] == [True]


@pytest.mark.parametrize("named", [
    "../private.m4a", "private.m4a", "config.env", "", "a\x00b.m4a"])
def test_nothing_else_is_opened(library, tmp_path, named):
    (tmp_path / "private.m4a").write_bytes(b"private")
    (library.recordings / "config.env").write_text("KEY=sample")
    _session_file(library.recordings, audio_path=named)
    assert library.svc.load_full(SID).audio_path in (named, None)
    assert library.client.get(f"/sessions/{SID}/audio").status_code == 404
    assert [s["audio_exists"] for s in library.svc.list_sessions()] == [False]


def test_a_link_beside_it_that_leads_out_is_not_followed(library, tmp_path):
    private = tmp_path / "private.m4a"
    private.write_bytes(b"private")
    (library.recordings / f"session_{SID}.m4a").symlink_to(private)
    _session_file(library.recordings)
    assert library.svc.load_full(SID).audio_path == PHONE_JSON["audio_path"]
    assert library.client.get(f"/sessions/{SID}/audio").status_code == 404


# ── processing ───────────────────────────────────────────────────────

class _Transcription:
    async def transcribe(self, path, **_):
        return [{"start": 0.0, "end": 1.0, "text": "Hello"}]


class _Diarization:
    """Reads the file the way the real one does: with libsndfile."""

    async def diarize(self, path, **_):
        self.info = sf.info(path)
        return [{"start": 0.0, "end": 1.0, "speaker": "SPEAKER_00"}]


def _recorder(library, tmp_path, monkeypatch):
    from utils import audio_utils
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(audio_utils, "_processing_temp_dir", lambda: scratch)
    recorder = recording_service.RecordingService(
        settings=SimpleNamespace(recordings_dir=str(library.recordings)))
    recorder._transcription, recorder._diarization = _Transcription(), _Diarization()
    recorder.scratch = scratch
    return recorder


def test_it_is_processed_from_a_wav_that_stays(library, tmp_path, monkeypatch):
    """Transcription reads an .m4a, but what tells speakers apart does
    not. The meeting keeps the WAV, as an import does."""
    sound = _sound(library.recordings)
    before = sound.read_bytes()
    _session_file(library.recordings)
    recorder = _recorder(library, tmp_path, monkeypatch)

    session = asyncio.run(recorder.process_session(library.svc.load_full(SID)))

    wav = library.recordings / f"session_{SID}.wav"
    assert session.audio_path == str(wav)
    assert recorder._diarization.info.samplerate == 16000
    assert recorder._diarization.info.duration == pytest.approx(2.0, abs=0.2)
    assert sound.read_bytes() == before
    assert list(recorder.scratch.iterdir()) == []
    assert [s.text for s in session.segments] == ["Hello"]
    assert session.audio_actual_duration_s == pytest.approx(2.0, abs=0.2)


def test_a_wav_that_cannot_be_read_is_made_again(library, tmp_path, monkeypatch):
    _sound(library.recordings)
    _session_file(library.recordings)
    wav = library.recordings / f"session_{SID}.wav"
    wav.write_bytes(b"RIFF")
    recorder = _recorder(library, tmp_path, monkeypatch)
    session = asyncio.run(recorder.process_session(library.svc.load_full(SID)))
    assert sf.info(session.audio_path).duration == pytest.approx(2.0, abs=0.2)


def test_a_broken_file_is_said_and_leaves_nothing(library, tmp_path, monkeypatch):
    (library.recordings / f"session_{SID}.m4a").write_bytes(b"not sound " * 400)
    _session_file(library.recordings)
    recorder = _recorder(library, tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="open"):
        asyncio.run(recorder.process_session(library.svc.load_full(SID)))
    assert list(recorder.scratch.iterdir()) == []
    assert sorted(p.suffix for p in library.recordings.iterdir()) == [".json", ".m4a"]


# ── cleaning up ──────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["recordings", "recordings/phone", "archive"])
def test_deleting_the_meeting_deletes_the_phones_file(library, tmp_path, where):
    sound = _sound(tmp_path / where)
    other = sound.with_name("session_B1B2C3D4.m4a")
    other.write_bytes(b"another meeting")
    _session_file(tmp_path / where)
    library.svc.delete(SID)
    assert not sound.exists()
    assert library.svc.list_sessions() == []
    assert other.exists()


def test_retention_clears_the_phones_file_with_the_wav(library):
    sound = _sound(library.recordings)
    wav = library.recordings / f"session_{SID}.wav"
    wav.write_bytes(b"RIFF" * 400)
    _session_file(library.recordings, audio_path=str(wav),
                  started_at="2026-01-05T09:30:00",
                  segments=[{"speaker_id": "SPEAKER_00", "start": 0.0,
                             "end": 1.0, "text": "Hello"}])
    kept = retention_service.cleanup(str(library.recordings), processed_days=0)
    assert kept["deleted_count"] == 0 and sound.exists()
    retention_service.cleanup(str(library.recordings), processed_days=7)
    assert not sound.exists() and not wav.exists()


def test_retention_leaves_a_recording_that_was_not_processed(library):
    """It is dated when it was recorded, which can be long before it
    synced, and the phone keeps no copy."""
    sound = _sound(library.recordings)
    for named in (PHONE_JSON["audio_path"], str(sound)):
        _session_file(library.recordings, audio_path=named,
                      started_at="2026-01-05T09:30:00")
        retention_service.cleanup(str(library.recordings), unprocessed_days=30)
        assert sound.exists()


@pytest.mark.parametrize("ended", ["renamed", "processed, nobody spoke"])
def test_a_phone_meeting_without_its_audio_is_not_a_ghost(
        library, tmp_path, monkeypatch, ended):
    """Ghosts are deleted without being asked for."""
    _sound(library.recordings)
    _session_file(library.recordings)
    session = library.svc.load_full(SID)
    if ended != "renamed":
        recorder = _recorder(library, tmp_path, monkeypatch)
        monkeypatch.setattr(_Transcription, "transcribe",
                            lambda self, path, **_: asyncio.sleep(0, []))
        session = asyncio.run(recorder.process_session(session))
    library.svc.save(session)
    for sound in library.recordings.glob("*.[mw][4a][av]"):
        sound.unlink()
    assert server._scan_ghost_sessions(str(library.recordings)) == []
