"""Two meetings with the same name keep separate files in a client's folder.

An export is named after its meeting. A call that is stopped and started
again from the same calendar entry gets the same name, so the second
transcript and summary took the place of the first.

These run the real session list, export service and worker body: which
name a file gets has to be the same everywhere it is worked out.
"""

import datetime
import os
from pathlib import Path

import pytest

from _app_import import import_app

import_app()
import server  # noqa: E402
from models.segment import Segment  # noqa: E402
from models.session import Session  # noqa: E402
from services import export_reconcile  # noqa: E402
from services.export_names import ExportNames  # noqa: E402
from services.export_service import ExportService  # noqa: E402
from services.session_service import SessionService  # noqa: E402

NAME = "Acme weekly - 2026-12-30"


class _Worker:
    def __init__(self):
        self.enqueued: list = []

    def enqueue(self, session_id, copy_audio=False):
        self.enqueued.append(session_id)

    def pending_count(self):
        return 0

    def drain(self):
        """Do the queued exports, as the worker thread would."""
        jobs, self.enqueued = self.enqueued, []
        for session_id in jobs:
            server._do_export_session(session_id, False)
        return jobs


@pytest.fixture
def app(tmp_path, monkeypatch):
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    folders = {"acme": tmp_path / "acme", "globex": tmp_path / "globex"}
    for f in folders.values():
        f.mkdir()

    class App:
        sessions = SessionService(str(recordings))
        exports = ExportService(str(recordings))
        worker = _Worker()
        acme, globex = folders["acme"], folders["globex"]

        def meeting(self, sid, start, text, *, name=NAME, client="Acme",
                    summary="", transcript=True):
            s = Session(session_id=sid)
            s.display_name, s.client = name, client
            s.started_at = datetime.datetime.fromisoformat(start)
            s.ended_at = s.started_at + datetime.timedelta(minutes=20)
            if transcript:
                s.segments = [Segment(speaker_id="SPEAKER_00", start=0.0,
                                      end=1.0, text=text)]
            s.summary = summary
            self.sessions.save(s)
            return s

        def files(self, folder=None):
            return sorted(p.name for p in (folder or self.acme).iterdir())

        def text(self, name):
            return (self.acme / name).read_text(encoding="utf-8")

    a = App()
    monkeypatch.setattr(server.svc, "session_svc", a.sessions, raising=False)
    monkeypatch.setattr(server.svc, "export_svc", a.exports, raising=False)
    monkeypatch.setattr(server, "_EXPORT_WORKER", a.worker)
    monkeypatch.setattr(server, "_EXPORT_NAMES",
                        ExportNames(tmp_path / "export_names.json"))
    monkeypatch.setattr(server, "_archive_session", lambda _sid: None)
    monkeypatch.setattr(
        server, "_export_folder_for_client",
        lambda c: str(folders[c.strip().lower()])
        if c.strip().lower() in folders else None)
    monkeypatch.setattr(
        server, "_client_export_folder",
        lambda s: server._export_folder_for_client(s.client or ""))
    return a


def test_the_second_call_does_not_replace_the_first(app):
    app.meeting("AA11", "2026-12-30T09:00:00", "first call")
    server._do_export_session("AA11", False)
    app.meeting("BB22", "2026-12-30T09:41:07", "second call")
    server._do_export_session("BB22", False)

    assert app.files() == [f"transcript_{NAME} 0941.txt",
                           f"transcript_{NAME}.txt"]
    assert "first call" in app.text(f"transcript_{NAME}.txt")
    assert "second call" in app.text(f"transcript_{NAME} 0941.txt")


def test_files_that_were_overwritten_before_are_put_right(app):
    """What an earlier version left: one file, with the second call in it."""
    app.meeting("AA11", "2026-12-30T09:00:00", "first call")
    second = app.meeting("BB22", "2026-12-30T09:41:07", "second call")
    app.exports.export_all(second, target_dir=str(app.acme), copy_audio=False)
    shared = app.acme / f"transcript_{NAME}.txt"
    os.utime(shared, (1_000_000, 1_000_000))

    assert server._reconcile_client("Acme")["queued"] == 2
    app.worker.drain()

    assert "first call" in app.text(f"transcript_{NAME}.txt")
    moved = app.acme / f"transcript_{NAME} 0941.txt"
    assert "second call" in moved.read_text(encoding="utf-8")
    # It was moved, not written again: it keeps its date in the folder.
    assert moved.stat().st_mtime == 1_000_000
    assert server._reconcile_client("Acme")["queued"] == 0


def test_a_summary_only_the_second_call_has_does_not_stay_under_the_firsts_name(app):
    app.meeting("AA11", "2026-12-30T09:00:00", "first call")
    second = app.meeting("BB22", "2026-12-30T09:41:07", "second call",
                         summary="About the second call.")
    app.exports.export_all(second, target_dir=str(app.acme), copy_audio=False)

    server._reconcile_client("Acme")
    app.worker.drain()

    assert f"summary_{NAME}.txt" not in app.files()
    assert "second call" in app.text(f"summary_{NAME} 0941.txt")


def test_the_sweep_agrees_and_settles(app):
    now = datetime.datetime.now().replace(microsecond=0)
    for sid, ago in (("AA11", 3), ("BB22", 2)):
        app.meeting(sid, (now - datetime.timedelta(hours=ago)).isoformat(),
                    f"call {sid}")
    server._sweep_recent_exports()
    app.worker.drain()
    assert len(app.files()) == 2
    assert server._sweep_recent_exports() == 0


def test_a_name_of_its_own_is_left_alone(app):
    app.meeting("AA11", "2026-12-30T09:00:00", "one")
    app.meeting("BB22", "2026-12-30T10:00:00", "two",
                name="Acme review - 2026-12-30")
    # The same name in another client's folder is no clash.
    app.meeting("CC33", "2026-12-30T11:00:00", "three", client="Globex")
    # Nor is a meeting that has nothing to export.
    app.meeting("DD44", "2026-12-30T08:00:00", "", transcript=False)
    for sid in ("AA11", "BB22", "CC33", "DD44"):
        server._do_export_session(sid, False)
    assert app.files() == ["transcript_Acme review - 2026-12-30.txt",
                           f"transcript_{NAME}.txt"]
    assert app.files(app.globex) == [f"transcript_{NAME}.txt"]


def test_an_earlier_call_processed_later_does_not_take_the_name(app):
    first = app.meeting("AA11", "2026-12-30T09:00:00", "", transcript=False)
    app.meeting("BB22", "2026-12-30T09:41:07", "second call")
    server._do_export_session("BB22", False)
    first.segments = [Segment(speaker_id="SPEAKER_00", start=0.0, end=1.0,
                              text="first call")]
    app.sessions.save(first)
    server._do_export_session("AA11", False)

    assert "second call" in app.text(f"transcript_{NAME}.txt")
    assert "first call" in app.text(f"transcript_{NAME} 0900.txt")


def test_the_export_button_uses_the_same_names(app, monkeypatch):
    import asyncio
    from routers import session_export
    monkeypatch.setattr(server.svc, "load_settings", lambda: None)
    app.meeting("AA11", "2026-12-30T09:00:00", "first call")
    app.meeting("BB22", "2026-12-30T09:41:07", "second call")
    out = asyncio.run(session_export.export_session("BB22"))
    assert [Path(p).name for p in out["paths"]] == [
        f"transcript_{NAME} 0941.txt"]


def test_a_meeting_that_cannot_be_read_does_not_hold_up_the_others(
        app, monkeypatch):
    app.meeting("AA11", "2026-12-30T09:00:00", "first call")
    app.meeting("BB22", "2026-12-30T09:41:07", "second call")
    real = app.sessions.load_full

    def load(sid):
        if sid == "BB22":
            raise OSError("not on this computer yet")
        return real(sid)
    monkeypatch.setattr(app.sessions, "load_full", load)
    server._do_export_session("AA11", False)
    assert "first call" in app.text(f"transcript_{NAME}.txt")


@pytest.mark.parametrize("gone", ["deleted", "offline", "other client"])
def test_a_name_stays_taken_when_its_meeting_is_gone(app, monkeypatch, gone):
    """Its file is still there, and may be the last copy of its text."""
    first = app.meeting("AA11", "2026-12-30T09:00:00", "first call")
    app.meeting("BB22", "2026-12-30T09:41:07", "second call")
    for sid in ("AA11", "BB22"):
        server._do_export_session(sid, False)

    if gone == "deleted":
        app.sessions.delete("AA11")
    elif gone == "other client":
        first.client = "Globex"
        app.sessions.save(first)
    else:
        real = app.sessions.list_sessions
        monkeypatch.setattr(app.sessions, "list_sessions", lambda: [
            r for r in real() if r["session_id"] != "AA11"])
    server._do_export_session("BB22", False)
    app.meeting("CC33", "2026-12-30T10:05:00", "third call")
    server._do_export_session("CC33", False)

    assert "first call" in app.text(f"transcript_{NAME}.txt")
    assert "second call" in app.text(f"transcript_{NAME} 0941.txt")
    assert "third call" in app.text(f"transcript_{NAME} 1005.txt")


def test_the_startup_pass_puts_right_a_mirror_folder_without_a_client(
        app, tmp_path, monkeypatch):
    from services.client_config_service import ClientConfigService
    from services.export_worker import resolve_export_folder
    mirror = tmp_path / "mirror"
    monkeypatch.setattr(server.svc, "client_cfg_svc",
                        ClientConfigService(tmp_path), raising=False)
    monkeypatch.setattr(server, "_export_folder_for_client",
                        lambda c: resolve_export_folder("", c, str(mirror)))
    for client in ("", "Initech"):
        app.meeting(f"AA{len(client)}", "2026-11-02T09:00:00", "first call",
                    client=client)
        second = app.meeting(f"BB{len(client)}", "2026-11-02T09:41:07",
                             "second call", client=client)
        folder = server._export_folder_for_client(client)
        app.exports.export_all(second, target_dir=folder, copy_audio=False)
    # One that shares no name is not copied by this.
    app.meeting("DD44", "2026-11-03T09:00:00", "x", client="", name="Other")

    server._reconcile_all_clients()
    app.worker.drain()

    for folder in ("Unfiled", "Initech"):
        assert app.files(mirror / folder) == [f"transcript_{NAME} 0941.txt",
                                              f"transcript_{NAME}.txt"]
        assert "first call" in (mirror / folder / f"transcript_{NAME}.txt"
                                ).read_text(encoding="utf-8")
    server._reconcile_all_clients()
    assert app.worker.drain() == []


def test_folders_that_differ_in_case_are_one(tmp_path):
    """They are on most Macs and on Windows, as in <mirror>/Zorg and
    <mirror>/ZORG for a client that was typed both ways."""
    names = ExportNames(tmp_path / "names.json")
    names.assign("/mirror/Zorg", [_row("A1", "2026-12-30T09:00:00")])
    assert names.assign("/mirror/ZORG", [
        _row("A2", "2026-12-30T09:41:07")]) == {"A2": " 0941"}


def test_known_names_need_no_look_at_the_library(app, monkeypatch):
    app.meeting("AA11", "2026-12-30T09:00:00", "first call")
    server._do_export_session("AA11", False)
    monkeypatch.setattr(app.sessions, "list_sessions",
                        lambda: pytest.fail("listed the whole library"))
    server._do_export_session("AA11", False)


def _row(sid, start, name=NAME):
    return {"session_id": sid, "display_name": name, "started_at": start,
            "has_transcript": True}


def test_every_meeting_gets_a_different_name(tmp_path):
    rows = [
        _row("A1", "2026-12-30T09:00:00"),
        _row("A2", "2026-12-30T09:41:07"),
        _row("A3", "2026-12-30T09:41:52"),          # the same minute
        _row("A4", "2026-12-30T09:41:52"),          # the same second
        _row("A5", None),                           # no start at all
        _row("A6", "2026-12-30T10:15:00"),
        _row("A7", "2026-12-30T08:00:00", f"{NAME} 1015"),  # named like it
        _row("A8", "2026-12-30T12:00:00", NAME.upper()),  # one file on a Mac
        _row("A9", "2026-12-30T13:00:00", NAME.replace("Acme", "Ac/me")),
    ]
    names = ExportNames(tmp_path / "names.json")
    # Whatever order they are listed in.
    got = names.assign("/x", rows[::-1])
    assert {k: v for k, v in got.items() if v} == {
        "A2": " 0941", "A3": " 094152", "A4": " A4", "A5": " A5",
        "A6": " 101500", "A8": " 1200", "A9": " 1300"}
    files = [f for r in rows for f in export_reconcile.expected_artifacts(
        r, got[r["session_id"]])]
    assert len({n.casefold() for n in files}) == len(rows)
    # They are kept, also over a restart and for a folder spelled otherwise.
    assert ExportNames(tmp_path / "names.json").assign("/y/../x/", rows) == got


@pytest.mark.parametrize("damage", ["{", "[]", '{"/x": 3}', '{"/x": {"names": []}}'])
def test_a_damaged_file_is_made_anew(tmp_path, damage):
    (tmp_path / "names.json").write_text(damage, encoding="utf-8")
    names = ExportNames(tmp_path / "names.json")
    assert names.assign("/x", [_row("A1", "2026-12-30T09:00:00")]) == {"A1": ""}
