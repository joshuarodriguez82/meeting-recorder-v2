"""What is changed on a meeting after it was sent reaches the hub.

The record names the speakers, the title and the project. Until 2.92.1
only a new client queued the meeting again, so a speaker who was named
later stayed "SPEAKER_03" on the hub.
"""
import asyncio
import json
from pathlib import Path

import pytest

from test_boot_smoke import isolated_server  # noqa: F401


@pytest.fixture
def server(isolated_server, monkeypatch):  # noqa: F811
    server = isolated_server
    monkeypatch.setattr(server, "svc", server.Services())
    monkeypatch.setattr(server, "_DELETED_SESSIONS", set())
    server.svc.load_settings()
    folder = Path(server.svc.session_svc.recordings_dir)
    (folder / "session_S1.json").write_text(json.dumps({
        "session_id": "S1", "display_name": "Kickoff", "client": "Acme",
        "project": "", "started_at": "2026-03-02T09:00:00",
        "segments": [
            {"start": i, "end": i + 1, "text": "Hello", "speaker_id": f"SPEAKER_0{i}"}
            for i in range(3)],
        "speakers": {f"SPEAKER_0{i}": {
            "speaker_id": f"SPEAKER_0{i}", "display_name": f"SPEAKER_0{i}"}
            for i in range(3)}}))
    server.queued = []
    monkeypatch.setattr(server, "_queue_hub_push", server.queued.append)
    return server


def test_naming_merging_and_unnaming_a_speaker(server):
    from routers import sessions
    asyncio.run(sessions.rename_speaker("S1", "SPEAKER_00", sessions.SpeakerRenameRequest(
        display_name="Jane Doe", save_profile=False)))
    assert server.queued == ["S1"]
    asyncio.run(sessions.merge_session_speakers("S1", sessions.SpeakerMergeRequest(
        speaker_ids=["SPEAKER_00", "SPEAKER_01"])))
    assert server.queued == ["S1"] * 2
    asyncio.run(sessions.reject_speaker_match("S1", "SPEAKER_00"))
    assert server.queued == ["S1"] * 3


@pytest.mark.parametrize("change,sent", [
    ({"display_name": "Cutover"}, True), ({"project": "Phase 2"}, True),
    ({"client": "Globex"}, True), ({"notes": "n"}, False)])
def test_editing_a_meeting(server, change, sent):
    asyncio.run(server.patch_session("S1", server.SessionPatchRequest(**change)))
    assert server.queued == (["S1"] if sent else [])


def test_renaming_and_deleting_a_project(server):
    from routers import clients
    asyncio.run(server.patch_session("S1", server.SessionPatchRequest(project="Phase 2")))
    server.queued.clear()
    done = asyncio.run(clients.rename_project("Acme", clients.ProjectRenameRequest(
        old_name="Phase 2", new_name=" Phase 3 ")))
    assert done == {"ok": True, "sessions_retagged": 1}
    meeting = server.svc.session_svc.load_full("S1")
    assert (meeting.client, meeting.project) == ("Acme", "Phase 3")

    done = asyncio.run(clients.delete_project("Acme", "Phase 3"))
    assert done == {"ok": True, "sessions_retagged": 1, "recordings_deleted": 0}
    meeting = server.svc.session_svc.load_full("S1")
    assert (meeting.client, meeting.project) == ("Acme", "")
    assert server.queued == ["S1"] * 2


def test_tagging_many_with_a_project(server):
    from routers import tagging
    asyncio.run(tagging.bulk_tag_sessions(tagging.BulkTagRequest(
        session_ids=["S1"], project="Phase 2")))
    assert server.queued == ["S1"]


def test_adding_a_client_that_is_there_keeps_its_folder(server, tmp_path):
    from routers import clients

    def put(name, **config):
        asyncio.run(clients.put_client_config(name, clients.ClientConfigDTO(**config)))

    put("Acme", export_folder=str(tmp_path / "acme"))
    put("acme ")
    assert server.svc.client_cfg_svc.get("Acme").export_folder == str(tmp_path / "acme")
    put("Zorg")
    assert server.svc.client_cfg_svc.get("Zorg").display_name == "Zorg"
