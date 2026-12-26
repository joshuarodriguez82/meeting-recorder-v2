"""
What saving Settings does to the running app, and what queues a meeting
for the Context Hub. The real app, with its data in a temporary folder.
"""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from models.session import Session
from test_boot_smoke import isolated_server  # noqa: F401
from utils import finalize_gate


@pytest.fixture
def app(isolated_server, monkeypatch):  # noqa: F811
    server = isolated_server
    monkeypatch.setattr(server, "svc", server.Services())
    monkeypatch.setattr(server, "_ensure_auto_record_service", lambda: None)
    server.svc.load_settings()
    return server


def _save(server, **changes):
    current = asyncio.run(server.get_settings())
    fields = current if isinstance(current, dict) else current.model_dump()
    payload = server.SettingsDTO(**{**fields, **changes})
    return asyncio.run(server.save_settings(payload))


def _push_threads():
    return sum(t.name in ("hub-push-worker", "portal-push-worker")
               for t in threading.enumerate())


def test_a_save_leaves_no_threads_behind(app):
    before = _push_threads()
    for name in ("a@example.com", "b@example.com", "c@example.com"):
        _save(app, email_to=name)
    assert app.svc.settings.email_to == "c@example.com"
    assert _push_threads() == before


def test_a_save_keeps_what_holds_locks_queues_and_audio(app):
    svc = app.svc
    kept = ("hub_push_svc", "hub_push_worker", "portal_push_svc",
            "portal_push_worker", "speaker_profile_svc", "recording_svc")
    before = [getattr(svc, name) for name in kept]
    svc.models_ready = True
    _save(app, silence_warn_min=7)
    assert [getattr(svc, name) for name in kept] == before
    assert svc.recording_svc._settings is svc.settings
    assert svc.recording_svc._settings.silence_warn_min == 7
    assert svc.models_ready, "the speech models are not affected"
    _save(app, whisper_model="tiny")
    assert not svc.models_ready


def test_another_recordings_folder_takes_the_hub_connection_along(app, tmp_path):
    old = app.svc.settings.recordings_dir
    app.svc.hub_push_svc._write({"@connection": {"hubUrl": "https://hub.example"}})
    (app.svc.hub_push_svc._dir / "portal_bindings.json").write_text('{"a": {}}')
    new = tmp_path / "elsewhere"
    _save(app, recordings_dir=str(new))
    assert app.svc.hub_push_svc._dir == new != old
    assert app.svc.hub_push_svc._read()["@connection"]
    assert (new / "portal_bindings.json").exists()


@pytest.mark.parametrize("busy", ["processing", "finishing"])
def test_the_folder_stays_while_a_meeting_is_worked_on(app, tmp_path, busy):
    before = app.svc.settings.recordings_dir

    def attempt():
        with pytest.raises(HTTPException) as refused:
            _save(app, recordings_dir=str(tmp_path / "elsewhere"))
        assert refused.value.status_code == 409
        _save(app, email_to="a@example.com")
    if busy == "processing":
        app.svc._begin_processing()
        attempt()
    else:
        with finalize_gate.finalize_slot():
            attempt()
    assert app.svc.settings.recordings_dir == before
    assert not (tmp_path / "elsewhere").exists()


def test_two_requests_at_the_start_build_everything_once(app, monkeypatch):
    built = []
    real = app.SessionService

    def slow(*args, **kwargs):
        built.append(1)
        time.sleep(0.1)
        return real(*args, **kwargs)
    monkeypatch.setattr(app, "SessionService", slow)
    fresh = app.Services()
    threads = [threading.Thread(target=fresh.load_settings) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert built == [1] and fresh.recording_svc is not None


def test_a_reload_that_fails_is_tried_again(app, monkeypatch):
    monkeypatch.setattr(app, "SearchService", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        app.svc.reload_settings()
    monkeypatch.undo()
    app.svc.search_svc = None
    app.svc.load_settings()
    assert app.svc.search_svc is not None


def test_models_chosen_during_a_load_are_the_ones_used(app, monkeypatch):
    svc = app.svc
    choice = {"is_configured": True, "hf_token": None, "max_speakers": 4,  # nosec B105 - no token
              "diarization_device": "auto"}
    svc.settings = SimpleNamespace(whisper_model="base", **choice)
    loaded = []

    def engine(model):
        loaded.append(model)
        svc.settings = SimpleNamespace(whisper_model="tiny", **choice)
        return f"engine {model}"
    monkeypatch.setattr(app, "TranscriptionEngine", engine)
    monkeypatch.setattr(app, "DiarizationEngine", lambda *a: "d")
    svc.ensure_models_loaded()
    assert loaded == ["base", "tiny"]
    assert svc.recording_svc._transcription == "engine tiny"


# ── What queues a meeting for the hub ────────────────────────────────

@pytest.fixture
def queued(app, monkeypatch):
    ids = []
    monkeypatch.setattr(app.svc.hub_push_worker, "enqueue", ids.append)
    session = Session("S1")
    session.client, session.summary = "Acme", "- Done"
    app.svc.session_svc.save(session)
    return ids


def test_tagging_a_processed_meeting_queues_it(app, queued):
    from routers.sessions import SessionPatchRequest, patch_session
    from routers.tagging import BulkTagRequest, bulk_tag_sessions
    asyncio.run(patch_session("S1", SessionPatchRequest(client="Acme", notes="x")))
    assert queued == [], "the client is the same"
    asyncio.run(patch_session("S1", SessionPatchRequest(client="Globex")))
    asyncio.run(bulk_tag_sessions(
        BulkTagRequest(session_ids=["S1"], client="Initech")))
    assert queued == ["S1", "S1"]


def test_a_renamed_client_moves_its_project_before_its_meetings(app, queued):
    from routers.clients import ClientRenameRequest, delete_client, rename_client
    hub = app.svc.hub_push_svc
    hub._write({"@connection": {"clientProjects": {
        "acme": {"projectId": "P-1", "projectName": "Acme"}}}})
    seen = []
    app.svc.hub_push_worker.enqueue = lambda sid: seen.append(
        (sid, list(hub._read()["@connection"]["clientProjects"])))
    asyncio.run(rename_client("Acme", ClientRenameRequest(new_name="Globex")))
    assert seen == [("S1", ["globex"])]
    asyncio.run(delete_client("Globex", untag_sessions=True))
    assert hub._read()["@connection"]["clientProjects"] == {}
    assert len(seen) == 1, "without a client there is nowhere to send it"


def test_the_worker_sends_only_what_can_be_sent(app, queued, monkeypatch):
    hub = app.svc.hub_push_svc
    pushed = []
    monkeypatch.setattr(hub, "push_session", lambda s: pushed.append(s.session_id))
    app.svc._push_to_hub("S1")
    assert pushed == [], "no hub is connected"
    monkeypatch.setattr(hub, "should_push", lambda c, p="": c == "Acme")
    app.svc._push_to_hub("S1")
    app.svc._push_to_hub("no such meeting")
    raw = Session("S2")
    raw.client = "Acme"
    app.svc.session_svc.save(raw)
    app.svc._push_to_hub("S2")
    assert pushed == ["S1"], "S2 has not been processed"


# ── Exports ──────────────────────────────────────────────────────────

def test_two_exports_at_once_stay_in_their_own_folders(tmp_path, monkeypatch):
    from services.export_service import ExportService
    service = ExportService(str(tmp_path / "library"))
    barrier = threading.Barrier(2, timeout=10)
    real = ExportService.export_summary

    def meet(self, session):
        barrier.wait()
        return real(self, session)
    monkeypatch.setattr(ExportService, "export_summary", meet)

    def export(client):
        session = Session(client)
        session.summary = session.action_items = f"About {client}"
        service.export_all(session, target_dir=str(tmp_path / client))
    threads = [threading.Thread(target=export, args=(c,)) for c in ("Acme", "Globex")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    for client in ("Acme", "Globex"):
        files = list((tmp_path / client).iterdir())
        assert len(files) == 2
        assert all(f"About {client}" in f.read_text() for f in files)
    assert list((tmp_path / "library").iterdir()) == []


def test_a_reload_that_fails_once_does_not_keep_the_old_speech_model(
        app, monkeypatch):
    svc = app.svc
    svc.models_ready = True
    real = svc.load_settings

    def fails():
        raise OSError("the folder is not there right now")
    monkeypatch.setattr(svc, "load_settings", fails)
    with pytest.raises(OSError):
        svc.reload_settings()
    monkeypatch.setattr(svc, "load_settings", real)
    svc.load_settings()
    assert svc.models_ready is False
