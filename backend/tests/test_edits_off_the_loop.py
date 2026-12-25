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
