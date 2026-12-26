"""replace_with_retry: a short lock on the target is waited out; anything
else is reported at once and the source file is kept."""

import errno
import json
from types import SimpleNamespace

import pytest

from tests._app_import import _stub_optional_modules

_stub_optional_modules()

from utils import atomic_io  # noqa: E402


@pytest.fixture
def naps(monkeypatch):
    taken = []
    monkeypatch.setattr(atomic_io.time, "sleep", taken.append)
    return taken


def _failing(monkeypatch, times, code):
    """os.replace fails ``times`` times with ``code``, then works."""
    real = atomic_io.os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] <= times:
            raise OSError(code, "simulated")
        return real(src, dst)

    monkeypatch.setattr(atomic_io.os, "replace", flaky)
    return calls


@pytest.mark.parametrize("code", [errno.EACCES, errno.EBUSY, errno.EPERM])
def test_a_short_lock_is_waited_out(tmp_path, monkeypatch, naps, code):
    src, dst = tmp_path / "new", tmp_path / "session.json"
    src.write_text("new"), dst.write_text("old")
    _failing(monkeypatch, 2, code)

    atomic_io.replace_with_retry(src, dst)

    assert dst.read_text() == "new"
    assert not src.exists()
    assert len(naps) == 2


def test_a_lock_that_stays_is_reported_and_nothing_is_lost(
        tmp_path, monkeypatch, naps):
    src, dst = tmp_path / "new", tmp_path / "session.json"
    src.write_text("new"), dst.write_text("old")
    _failing(monkeypatch, 99, errno.EACCES)

    with pytest.raises(OSError):
        atomic_io.replace_with_retry(src, dst)

    assert (src.read_text(), dst.read_text()) == ("new", "old")
    assert sum(naps) < 5


def test_other_errors_are_not_retried(tmp_path, monkeypatch, naps):
    calls = _failing(monkeypatch, 99, errno.ENOSPC)
    with pytest.raises(OSError):
        atomic_io.replace_with_retry(tmp_path / "a", tmp_path / "b")
    assert calls["n"] == 1 and naps == []


def test_saving_a_session_survives_a_short_lock(tmp_path, monkeypatch, naps):
    from models.session import Session
    from services.session_service import SessionService
    svc = SessionService(str(tmp_path))
    session = Session(session_id="L1")
    session.display_name = "Weekly sync"
    _failing(monkeypatch, 1, errno.EACCES)

    svc.save(session)

    assert svc.load_full("L1").display_name == "Weekly sync"


def test_the_start_stub_survives_a_short_lock(tmp_path, monkeypatch, naps):
    """This write logs its failures and carries on, so a lock here used
    to cost the crash-recovery stub without a visible error."""
    from models.session import Session
    from services.recording_service import RecordingService
    svc = RecordingService(
        settings=SimpleNamespace(recordings_dir=str(tmp_path)))
    _failing(monkeypatch, 1, errno.EACCES)

    svc._write_session_stub(Session(session_id="L2"))

    saved = json.loads((tmp_path / "session_L2.json").read_text())
    assert saved["session_id"] == "L2"


# ── Copies and text files for other machines ────────────────────────

def test_an_interrupted_copy_leaves_the_old_file(tmp_path, monkeypatch):
    src, dst = tmp_path / "src.json", tmp_path / "out" / "session_A.json"
    dst.parent.mkdir()
    src.write_text("new " * 100), dst.write_text("old")

    def dies_half_way(a, b):
        with open(b, "w") as f:
            f.write("new ")
        raise OSError(errno.EIO, "network drive went away")
    monkeypatch.setattr(atomic_io.shutil, "copy2", dies_half_way)

    with pytest.raises(OSError):
        atomic_io.copy_atomic(src, dst)
    assert dst.read_text() == "old"
    assert [p.name for p in dst.parent.iterdir()] == ["session_A.json"]


def test_a_copy_keeps_the_time_the_session_was_changed(tmp_path):
    """Two machines decide whose copy is newer by it."""
    src, dst = tmp_path / "a", tmp_path / "b"
    src.write_text("x")
    atomic_io.os.utime(src, (1_700_000_000, 1_700_000_000))
    atomic_io.copy_atomic(src, dst)
    assert dst.stat().st_mtime == 1_700_000_000


def test_a_file_being_written_is_not_mistaken_for_a_session(tmp_path,
                                                            monkeypatch):
    seen = []

    def look(src, dst):
        seen.extend(p.name for p in tmp_path.glob("session_*"))
        atomic_io.os.rename(src, dst)
    monkeypatch.setattr(atomic_io, "replace_with_retry", look)
    atomic_io.write_text_atomic(tmp_path / "session_A.json", "{}")
    assert seen == []
    assert (tmp_path / "session_A.json").read_text() == "{}"


def test_the_archive_copy_repairs_itself_after_an_interruption(
        tmp_path, monkeypatch):
    """Half a file, newer than its source, was skipped by the "same or
    newer" check on every later run."""
    from tests._app_import import import_app
    import_app()
    import server
    local, cloud = tmp_path / "rec", tmp_path / "cloud"
    local.mkdir()
    (local / "session_ABCD1234.json").write_text('{"whole": true}')
    atomic_io.os.utime(local / "session_ABCD1234.json", (1e9, 1e9))
    monkeypatch.setattr(server.svc, "settings",
                        SimpleNamespace(recordings_dir=str(local)))
    monkeypatch.setattr(server, "_session_archive_dir", lambda: str(cloud))
    real = atomic_io.shutil.copy2

    def cut_off(a, b):
        with open(b, "w") as f:
            f.write('{"who')
        raise OSError(errno.EIO, "network drive went away")
    monkeypatch.setattr(atomic_io.shutil, "copy2", cut_off)
    with pytest.raises(OSError):
        server._archive_session("ABCD1234")
    monkeypatch.setattr(atomic_io.shutil, "copy2", real)
    server._archive_session("ABCD1234")
    assert json.loads((cloud / "session_ABCD1234.json").read_text()) == {
        "whole": True}


def test_an_interrupted_export_leaves_the_last_one(tmp_path, monkeypatch):
    from services.export_service import ExportService
    path = tmp_path / "summary.txt"
    path.write_text("last week's summary")
    monkeypatch.setattr(
        atomic_io.os, "fsync",
        lambda fd: (_ for _ in ()).throw(OSError(errno.ENOSPC, "disk full")))
    with pytest.raises(OSError):
        ExportService._write_text_if_changed(path, "this week's summary")
    assert path.read_text() == "last week's summary"
