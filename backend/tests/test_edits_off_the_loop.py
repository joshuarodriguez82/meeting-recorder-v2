"""Slow disks and double clicks.

The recordings folder can be a cloud drive that takes seconds to answer.
"""
import asyncio
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from test_boot_smoke import isolated_server  # noqa: F401


@pytest.fixture
def server(isolated_server, monkeypatch):  # noqa: F811
    server = isolated_server
    monkeypatch.setattr(server, "svc", server.Services())
    monkeypatch.setattr(server, "_DELETED_SESSIONS", set())
    server.svc.load_settings()
    folder = Path(server.svc.session_svc.recordings_dir)
    (folder / "session_S1.json").write_text(json.dumps({
        "session_id": "S1", "display_name": "Kickoff", "client": "",
        "project": "", "started_at": "2026-03-02T09:00:00"}))
    return server


def test_two_edits_at_once_are_both_kept_and_nothing_else_waits(
        server, monkeypatch):
    store = server.svc.session_svc
    real = store.load_full

    def slow(session_id):
        session = real(session_id)
        time.sleep(0.2)
        return session
    monkeypatch.setattr(store, "load_full", slow)
    late = []

    async def run():
        async def beat():
            while True:
                before = time.monotonic()
                await asyncio.sleep(0.01)
                late.append(time.monotonic() - before)
        clock = asyncio.create_task(beat())
        await asyncio.sleep(0)
        await asyncio.gather(
            server.patch_session("S1", server.SessionPatchRequest(client="Acme")),
            server.patch_session("S1", server.SessionPatchRequest(notes="n")))
        clock.cancel()
    asyncio.run(run())
    saved = real("S1")
    assert (saved.client, saved.notes) == ("Acme", "n")
    assert max(late) < 0.15


def test_a_missing_meeting_is_still_a_404(server):
    with pytest.raises(HTTPException) as refused:
        asyncio.run(server.patch_session(
            "NOPE", server.SessionPatchRequest(notes="n")))
    assert refused.value.status_code == 404


def test_a_second_click_does_not_start_a_second_install(server, monkeypatch):
    from routers.gpu import GpuInstallRequest, gpu_install
    go, started = threading.Event(), []

    def install(args):
        started.append(args)
        server._gpu_task_state["phase"] = "error"
        go.wait(5)
    # A thread that has not got going yet, which is when the second click
    # found nothing running.
    monkeypatch.setattr(server, "_run_pip_install", install)
    asyncio.run(gpu_install(GpuInstallRequest(backend="cpu")))
    try:
        with pytest.raises(HTTPException) as refused:
            asyncio.run(gpu_install(GpuInstallRequest(backend="cpu")))
        assert refused.value.status_code == 409
    finally:
        go.set()
    for _ in range(200):
        if not server._gpu_task_state["running"]:
            break
        time.sleep(0.01)
    assert not server._gpu_task_state["running"]
    assert len(started) == 1


def test_a_background_task_is_held_until_it_is_done(server):
    async def run():
        task = server._in_background(asyncio.sleep(0))
        assert task in server._BACKGROUND_TASKS
        await task
        await asyncio.sleep(0)
        assert task not in server._BACKGROUND_TASKS
    asyncio.run(run())


def _slow_reads(server, monkeypatch):
    store = server.svc.session_svc
    real = store.load_full

    def slow(session_id):
        session = real(session_id)
        time.sleep(0.2)
        return session
    monkeypatch.setattr(store, "load_full", slow)
    return real


def test_tagging_and_editing_at_once_are_both_kept(server, monkeypatch):
    from routers.tagging import BulkTagRequest, bulk_tag_sessions
    real = _slow_reads(server, monkeypatch)

    async def run():
        await asyncio.gather(
            server.patch_session("S1", server.SessionPatchRequest(notes="n")),
            bulk_tag_sessions(BulkTagRequest(session_ids=["S1"], client="Acme")))
    asyncio.run(run())
    saved = real("S1")
    assert (saved.client, saved.notes) == ("Acme", "n")


def test_a_deleted_meeting_is_not_written_back_by_an_edit(server, monkeypatch):
    real = _slow_reads(server, monkeypatch)

    async def run():
        edit = asyncio.create_task(server.patch_session(
            "S1", server.SessionPatchRequest(notes="n")))
        await asyncio.sleep(0.05)
        await server.delete_session("S1")
        await edit
    asyncio.run(run())
    assert real("S1") is None


def test_no_edit_waits_for_a_voiceprint(server, monkeypatch):
    path = Path(server.svc.session_svc.recordings_dir) / "session_S1.json"
    data = json.loads(path.read_text())
    data["speakers"] = {"SPEAKER_00": {
        "speaker_id": "SPEAKER_00", "display_name": "SPEAKER_00"}}
    path.write_text(json.dumps(data))
    reading, go = threading.Event(), threading.Event()

    def compute(session):
        reading.set()
        go.wait(5)
        session.speakers["SPEAKER_00"].embedding = [1.0, 0.0]
        return True
    monkeypatch.setattr(server, "_ensure_session_embeddings", compute)

    async def run():
        rename = asyncio.create_task(server.rename_speaker(
            "S1", "SPEAKER_00", server.SpeakerRenameRequest(display_name="Jane Doe")))
        await asyncio.to_thread(reading.wait, 5)
        await asyncio.wait_for(server.patch_session(
            "S1", server.SessionPatchRequest(notes="n")), 2)
        go.set()
        return await rename
    try:
        answer = asyncio.run(run())
    finally:
        go.set()
    assert answer["profile_action"] == "created"
    saved = server.svc.session_svc.load_full("S1")
    assert saved.notes == "n"
    assert saved.speakers["SPEAKER_00"].display_name == "Jane Doe"
    assert saved.speakers["SPEAKER_00"].embedding == [1.0, 0.0]


def test_a_recording_has_its_details_from_the_first_moment(server, monkeypatch):
    from services import recording_service
    seen = []

    def start(self):
        data = server.svc.session_svc.load(server.svc.recording_svc.current_session.session_id)
        seen.append((data["display_name"], data["client"], data["organizer"]))
        raise OSError("no device")
    monkeypatch.setattr(recording_service.AudioCapture, "start", start)
    with pytest.raises(RuntimeError):
        server._start_recording_sync(server.StartRecordingRequest(
            meeting_name="Kickoff", client="Acme", organizer="Jane Doe"))
    assert seen == [("Kickoff", "Acme", "Jane Doe")]


def test_an_edit_while_the_recording_is_finished_is_kept(server):
    """The finished recording is saved from memory once more, when the
    next one can be running already."""
    from routers.tagging import BulkTagRequest, bulk_tag_sessions
    store, rec = server.svc.session_svc, server.svc.recording_svc
    session = store.load_full("S1")
    rec._unsaved["S1"] = session

    def finish(expected=None):
        rec._session = None
        asyncio.run(server.patch_session(
            "S1", server.SessionPatchRequest(notes="n")))
        asyncio.run(bulk_tag_sessions(
            BulkTagRequest(session_ids=["S1"], client="Acme")))
        server._retag_sessions(["S1"], project="Phase 2")
        return session
    rec.stop_recording = finish
    server._stop_recording_sync()
    saved = store.load_full("S1")
    assert (saved.client, saved.project, saved.notes) == ("Acme", "Phase 2", "n")
    assert rec.unsaved_session("S1") is None


def test_a_slow_edit_does_not_undo_the_finished_recording(server, monkeypatch):
    from datetime import datetime
    real = _slow_reads(server, monkeypatch)
    session = real("S1")
    rec = server.svc.recording_svc
    rec._unsaved["S1"] = session
    ended = datetime(2026, 3, 2, 10)

    def finish(expected=None):
        session.ended_at = ended
        return session
    rec.stop_recording = finish

    async def run():
        edit = asyncio.create_task(server.patch_session(
            "S1", server.SessionPatchRequest(notes="n")))
        await asyncio.sleep(0.05)
        await asyncio.to_thread(server._stop_recording_sync)
        await edit
    asyncio.run(run())
    saved = real("S1")
    assert (saved.ended_at, saved.notes) == (ended, "n")


def test_an_edit_that_waited_for_the_final_save_outlives_auto_process(
        server, monkeypatch):
    """The marker that restarts processing after a crash is written the
    moment the edit gets its turn."""
    store, rec = server.svc.session_svc, server.svc.recording_svc
    real, save = store.load_full, store.save
    session = real("S1")
    rec._unsaved["S1"] = session
    rec.stop_recording = lambda expected=None: session
    monkeypatch.setattr(
        server, "_auto_process_session", lambda *a: asyncio.sleep(0))
    object.__setattr__(server.svc.settings, "auto_process_after_stop", True)
    _slow_reads(server, monkeypatch)

    def slow_save(s):
        time.sleep(0.15)
        return save(s)
    monkeypatch.setattr(store, "save", slow_save)

    async def run():
        stop = asyncio.create_task(
            asyncio.to_thread(server._stop_recording_sync))
        await asyncio.sleep(0.05)
        edit = asyncio.create_task(server.patch_session(
            "S1", server.SessionPatchRequest(client="Acme")))
        server._maybe_auto_process(await stop)
        await edit
        while server._BACKGROUND_TASKS:
            await asyncio.sleep(0.01)
    try:
        asyncio.run(run())
    finally:
        server._auto_processed_sessions.discard("S1")
    saved = real("S1")
    assert saved.client == "Acme"
    assert saved.auto_process_pending


def _edited_while(server, monkeypatch, **changes):
    """process_session that takes a while, in which the user edits."""
    async def work(session):
        await server.patch_session(
            "S1", server.SessionPatchRequest(**changes))
        return session
    monkeypatch.setattr(server.svc.recording_svc, "process_session", work)
    monkeypatch.setattr(server.svc, "load_settings", lambda: None)
    monkeypatch.setattr(server.svc, "ensure_models_loaded", lambda: None)
    monkeypatch.setattr(
        type(server.svc.settings), "is_configured", property(lambda s: True))


def test_an_edit_while_a_meeting_is_transcribed_is_kept(server, monkeypatch):
    _edited_while(server, monkeypatch, client="Acme", notes="n",
                  display_name="Renamed")
    asyncio.run(server.process_full(
        "S1", server.ProcessFullRequest(template="General")))
    saved = server.svc.session_svc.load_full("S1")
    assert (saved.client, saved.notes, saved.display_name) == (
        "Acme", "n", "Renamed")


def test_an_edit_while_a_meeting_is_processed_by_hand_is_kept(
        server, monkeypatch):
    _edited_while(server, monkeypatch, client="Acme")
    asyncio.run(server.process_session("S1"))
    assert server.svc.session_svc.load_full("S1").client == "Acme"


def test_a_template_chosen_while_a_meeting_is_transcribed_is_kept(
        server, monkeypatch):
    _edited_while(server, monkeypatch, template="Interview")
    asyncio.run(server.process_session("S1"))
    assert server.svc.session_svc.load_full("S1").template == "Interview"


def _line(text="hello", speaker="A", start=0):
    from models.session import Segment
    return Segment(speaker_id=speaker, start=start, end=start + 1, text=text)


def test_a_transcript_is_saved_over_a_file_that_cannot_be_read(
        server, monkeypatch):
    """A half-synced file, at the end of minutes of transcribing."""
    _edited_while(server, monkeypatch)
    store = server.svc.session_svc

    async def work(session):
        session.segments = [_line()]
        (Path(store.recordings_dir) / "session_S1.json").write_text("{half")
        return session
    monkeypatch.setattr(server.svc.recording_svc, "process_session", work)
    asyncio.run(server.process_session("S1"))
    assert store.load_full("S1").segments


def test_a_meeting_deleted_while_it_is_processed_stays_deleted(
        server, monkeypatch):
    _edited_while(server, monkeypatch)

    async def work(session):
        await server.delete_session("S1")
        return session
    monkeypatch.setattr(server.svc.recording_svc, "process_session", work)
    with pytest.raises(HTTPException, match="deleted"):
        asyncio.run(server.process_session("S1"))
    assert server.svc.session_svc.load_full("S1") is None


def test_a_name_given_while_a_voice_is_learned_is_kept(server):
    from models.session import Speaker
    store = server.svc.session_svc
    before = store.load_full("S1")
    before.speakers = {"A": Speaker("A"), "B": Speaker("B")}
    before.segments = [_line(), _line(speaker="B", start=1)]
    store.save(before)
    worked_on = store.load_full("S1")
    worked_on.speakers["A"].embedding = [1.0, 0.0]
    worked_on.speakers["B"].embedding = [0.0, 1.0]
    edited = store.load_full("S1")
    edited.speakers["A"].display_name = "Jane Poe"
    del edited.speakers["B"]    # merged into A
    store.save(edited)
    server._save_after_work(worked_on, voices=["A", "B"])
    saved = store.load_full("S1")
    assert list(saved.speakers) == ["A"]
    assert saved.speakers["A"].display_name == "Jane Poe"
    assert saved.speakers["A"].embedding == [1.0, 0.0]


def test_someone_renamed_while_a_voice_is_learned_keeps_their_own_profile(
        server):
    from models.session import Speaker
    store = server.svc.session_svc
    before = store.load_full("S1")
    before.speakers = {"A": Speaker("A", display_name="Jane Doe")}
    before.segments = [_line()]
    store.save(before)
    worked_on = store.load_full("S1")
    worked_on.speakers["A"].profile_id = "jane"
    edited = store.load_full("S1")
    edited.speakers["A"].display_name = "Rick Roe"
    edited.speakers["A"].profile_id = "rick"
    store.save(edited)
    server._save_after_work(worked_on, voices=["A"])
    saved = store.load_full("S1").speakers["A"]
    assert (saved.display_name, saved.profile_id) == ("Rick Roe", "rick")


def test_a_deleted_meeting_with_a_locked_copy_stays_deleted(
        server, monkeypatch):
    """The copy in an archive folder is held by the sync client."""
    _edited_while(server, monkeypatch)
    store = server.svc.session_svc

    async def work(session):
        await server.delete_session("S1")

        def locked(_sid):
            raise ValueError("none could be read")
        monkeypatch.setattr(store, "load_full", locked)
        return session
    monkeypatch.setattr(server.svc.recording_svc, "process_session", work)
    with pytest.raises(HTTPException, match="deleted"):
        asyncio.run(server.process_session("S1"))
    assert not (Path(store.recordings_dir) / "session_S1.json").exists()


class _EditingAI:
    """Every AI call takes long enough for the user to tag the meeting."""
    cache_stats = None

    def __init__(self, server):
        self.server = server

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        async def call(*args, **kwargs):
            await self.server.patch_session(
                "S1", self.server.SessionPatchRequest(client="Acme"))
            return {} if name == "extract_structured" else "Made by the AI"
        return call


@pytest.mark.parametrize("run", [
    lambda s: s.process_full("S1", s.ProcessFullRequest(template="General")),
    lambda s: s.summarize_session("S1", s.TemplateRequest(template="General")),
    lambda s: s.action_items("S1"),
    lambda s: s.make_catch_up("S1"),
    lambda s: s._extract_and_save("S1", "extract_decisions", "decisions"),
    lambda s: s._extract_structured_and_save("S1"),
], ids=["process_full", "summarize", "action_items", "catch_up",
        "one_extractor", "structured"])
def test_a_tag_set_while_the_ai_works_is_kept(server, monkeypatch, run):
    store = server.svc.session_svc
    session = store.load_full("S1")
    session.segments = [_line()]
    store.save(session)
    _edited_while(server, monkeypatch)    # an app that is set up
    monkeypatch.setattr(server.svc, "summarizer", _EditingAI(server))

    async def catch_up(session, *a):
        await server.svc.summarizer.summarize()
        session.catch_up = "Made by the AI"
        return "ok"
    monkeypatch.setattr(server, "_make_catch_up", catch_up)
    monkeypatch.setattr(server, "_auto_extract_commitments",
                        lambda s: asyncio.sleep(0))
    asyncio.run(run(server))
    assert store.load_full("S1").client == "Acme"


def test_edits_while_the_ai_works_are_kept_with_what_it_made(server):
    from models.session import Speaker
    store = server.svc.session_svc
    before = store.load_full("S1")
    before.speakers = {"SPEAKER_00": Speaker("SPEAKER_00")}
    store.save(before)
    worked_on = store.load_full("S1")
    edited = store.load_full("S1")
    edited.client = "Acme"
    edited.speakers["SPEAKER_00"].display_name = "Jane Doe"
    store.save(edited)
    worked_on.summary = "Made by the AI"
    server._save_after_work(worked_on)
    saved = store.load_full("S1")
    assert (saved.client, saved.summary) == ("Acme", "Made by the AI")
    assert saved.speakers["SPEAKER_00"].display_name == "Jane Doe"


def test_an_install_is_complete_only_after_its_last_step(server, monkeypatch):
    from routers import gpu
    seen = []

    def install(args):
        server._gpu_task_state.update(phase="complete", message="Restart")
    monkeypatch.setattr(server, "_run_pip_install", install)
    monkeypatch.setattr(gpu.subprocess, "run", lambda *a, **k: seen.append(
        (server._gpu_task_state["running"], server._gpu_task_state["phase"])))
    asyncio.run(gpu.gpu_install(gpu.GpuInstallRequest(backend="cpu")))
    for _ in range(200):
        if not server._gpu_task_state["running"]:
            break
        time.sleep(0.01)
    assert seen == [(True, "installing")]
    assert (server._gpu_task_state["phase"], server._gpu_task_state["message"]) \
        == ("complete", "Restart")
