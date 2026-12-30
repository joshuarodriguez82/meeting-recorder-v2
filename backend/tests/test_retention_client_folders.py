"""Audio cleanup in the clients' folders, where people keep their own files
beside the copies the recorder made.
"""

from __future__ import annotations

import datetime
import json
import os

import pytest

from services import retention_service


@pytest.fixture
def folders(tmp_path):
    recordings, client = tmp_path / "recordings", tmp_path / "Acme"
    recordings.mkdir()
    client.mkdir()
    return recordings, client


def _ago(days):
    return datetime.datetime.now() - datetime.timedelta(days=days)


def _meeting(recordings, sid, days_old, *, copies=(), transcript=True, **more):
    (recordings / f"session_{sid}.json").write_text(json.dumps({
        "session_id": sid, "display_name": "Weekly sync",
        "started_at": _ago(days_old).isoformat(),
        "audio_path": str(recordings / f"session_{sid}.wav"),
        "segments": [{"text": "Hello"}] if transcript else [],
        "exported_audio_paths": [str(c) for c in copies], **more}))


def _file(path, days_old=0.0):
    path.write_bytes(b"x" * 10)
    when = _ago(days_old).timestamp()
    os.utime(path, (when, when))
    return path


def _clean(folders, **how):
    recordings, client = folders
    return retention_service.cleanup(
        str(recordings), client_export_dirs=[str(client)], **how)


@pytest.mark.parametrize("tracked", [True, False])
@pytest.mark.parametrize("ids", [("AAAA1111", "BBBB2222"), ("BBBB2222", "AAAA1111")])
def test_a_copy_two_meetings_share_goes_by_the_newer_one(folders, tracked, ids):
    """The export is named after the meeting, so the newer one's audio
    took the place of the older one's."""
    recordings, client = folders
    copy = _file(client / "Weekly sync.wav")
    old, new = ids
    _meeting(recordings, old, 300, copies=[copy] if tracked else [])
    _meeting(recordings, new, 1, copies=[copy] if tracked else [])
    assert _clean(folders)["deleted_count"] == 0
    assert copy.exists()
    _meeting(recordings, new, 8, copies=[copy] if tracked else [])
    assert _clean(folders)["deleted_count"] == 1
    assert not copy.exists()


def test_a_newer_meeting_that_waits_for_processing_keeps_it_too(folders):
    recordings, client = folders
    copy = _file(client / "Weekly sync.wav")
    _meeting(recordings, "AAAA1111", 300, copies=[copy])
    _meeting(recordings, "BBBB2222", 10, copies=[copy], transcript=False)
    _clean(folders)
    assert copy.exists()


@pytest.mark.parametrize("named", ["x.docx", "x", "x.WAV.xlsx", 7])
def test_a_document_named_like_a_meeting_is_not_deleted(folders, named):
    recordings, client = folders
    theirs = [_file(client / f"Weekly sync{end}", 300)
              for end in (".docx", ".xlsx", "")]
    _meeting(recordings, "AAAA1111", 300, audio_path=named)
    _clean(folders)
    assert all(p.exists() for p in theirs)


def test_what_is_the_recorders_own_there_and_what_is_not(folders):
    _, client = folders
    gone = [_file(client / "Kickoff - 2026-01-05.wav"),
            _file(client / "session_ABCD1234.m4a", 30)]
    kept = [_file(client / "Kickoff.wav", 300),
            _file(client / "Kickoff - 2026-01-05.docx", 300),
            _file(client / "Kickoff - 2026-13-45.wav"),
            _file(client / "session_ABCD9999.wav", 1),
            _file(client / f"Kickoff - {_ago(2).date()}.wav", 300)]
    before = _clean(folders, dry_run=True)
    assert all(p.exists() for p in gone) and before["deleted_count"] == 2
    assert _clean(folders) == before
    assert [p.exists() for p in gone] == [False, False]
    assert all(p.exists() for p in kept)


def test_zero_days_means_never(folders):
    recordings, client = folders
    done = _file(client / "Weekly sync.wav", 300)
    _meeting(recordings, "AAAA1111", 300, copies=[done])
    _file(client / "Kickoff - 2026-01-05.wav")
    assert _clean(folders, processed_days=0, unprocessed_days=0)["deleted_count"] == 0


def test_a_meeting_without_a_date_goes_by_its_file(folders):
    recordings, client = folders
    new, old = _file(client / "New one.wav", 1), _file(client / "Old one.wav", 30)
    _meeting(recordings, "AAAA1111", 0, display_name="New one", started_at=None)
    _meeting(recordings, "BBBB2222", 0, display_name="Old one", started_at="soon")
    _clean(folders)
    assert new.exists() and not old.exists()


def test_a_newer_meeting_that_names_no_audio_keeps_it_too(folders):
    recordings, client = folders
    copy = _file(client / "Weekly sync.wav")
    _meeting(recordings, "AAAA1111", 300, copies=[copy])
    _meeting(recordings, "BBBB2222", 1, audio_path=None)
    dated = _file(client / "Call - 2026-01-05.wav")
    _meeting(recordings, "CCCC3333", 1, audio_path=None, transcript=False,
             display_name="Call - 2026-01-05")
    _clean(folders)
    assert copy.exists() and dated.exists()


def test_a_file_called_like_a_meeting_without_audio_is_not_its_copy(folders):
    recordings, client = folders
    theirs = _file(client / "Weekly sync.wav", 300)
    _meeting(recordings, "AAAA1111", 300, audio_path=None)
    _clean(folders)
    assert theirs.exists()


@pytest.mark.parametrize("days_old,stays", [(1, True), (30, False)])
def test_a_meeting_that_cannot_be_read_now_may_be_the_newer_one(
        folders, days_old, stays):
    recordings, client = folders
    copy = _file(client / "Weekly sync.wav", days_old)
    _meeting(recordings, "AAAA1111", 300, copies=[copy])
    (recordings / "session_BBBB2222.json").write_text('{"session_id": "BB')
    _clean(folders)
    assert copy.exists() is stays


def test_a_renamed_meeting_keeps_the_copy_another_computer_made(folders):
    recordings, client = folders
    copy = _file(client / "Weekly sync.wav")
    _meeting(recordings, "AAAA1111", 300, copies=[copy])
    _meeting(recordings, "BBBB2222", 1, display_name="Kickoff",
             copies=[r"D:\Clients\Acme\Weekly sync.wav"])
    _clean(folders)
    assert copy.exists()


def test_a_trial_run_counts_a_copy_once(folders):
    recordings, client = folders
    copy = _file(client / "Weekly sync.wav")
    _meeting(recordings, "AAAA1111", 300, copies=[copy])
    before = _clean(folders, dry_run=True)
    assert before["deleted_count"] == 1
    assert _clean(folders) == before


@pytest.mark.parametrize("damage", [
    {"exported_audio_paths": 7}, {"exported_audio_paths": "Weekly sync.wav"},
    {"exported_audio_paths": [None, 3]}, {"display_name": 5},
    {"display_name": ["a"]}, {"audio_path": ["a"]}, {"started_at": 12}])
def test_a_damaged_meeting_does_not_stop_the_rest(folders, damage):
    recordings, _ = folders
    _meeting(recordings, "AAAA1111", 300, **damage)
    due = _file(recordings / "session_BBBB2222.wav", 300)
    _meeting(recordings, "BBBB2222", 300)
    retention_service.folder_stats(str(recordings))
    _clean(folders)
    assert not due.exists()


def test_a_client_folder_that_cannot_be_listed_does_not_stop_the_rest(
        folders, monkeypatch):
    recordings, client = folders
    left = _file(recordings / "_recording_AAAA1111.wav", 3)
    listing = type(client).iterdir

    def iterdir(self):
        if self == client.resolve():
            raise PermissionError("offline")
        return listing(self)
    monkeypatch.setattr(type(client), "iterdir", iterdir)
    _clean(folders)
    assert not left.exists()
