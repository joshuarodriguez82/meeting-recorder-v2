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

    svc.save_session_stub(Session(session_id="L2"))

    saved = json.loads((tmp_path / "session_L2.json").read_text())
    assert saved["session_id"] == "L2"
