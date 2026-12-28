"""Context Hub routes: the Settings connection and the older per-client bindings."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from _app_import import import_app

import_app()
import server  # noqa: E402  (after import_app's env and stubs)
from routers import hub as hub_routes  # noqa: E402
from services import hub_push_service as hps  # noqa: E402


class _Worker:
    def __init__(self):
        self.queued = []

    def enqueue(self, session_id):
        self.queued.append(session_id)

    def start_run(self, session_ids):
        self.queued += session_ids

    def progress(self):
        return {"total": len(self.queued)}


def _hub_svc(tmp_path, monkeypatch, scopes):
    """A real HubPushService with bindings written for ``scopes``, a token
    present for each, and no network."""
    store = {}
    monkeypatch.setattr(hps.secrets, "get_secret", lambda k: store.get(k, ""))
    monkeypatch.setattr(hps.secrets, "set_secret",
                        lambda k, v: store.update({k: v}) or True)
    svc = hps.HubPushService(tmp_path)
    data = {}
    for client, project in scopes:
        scope = hps.scope_key(client, project)
        data[scope] = {
            "client": client, "project": project,
            "hubUrl": "https://hub.example.com", "workspaceId": "ws-personal",
            "projectId": "P-10", "enabled": True, "broken": False,
            "pushed_sessions": ["old-1", "old-2"],
            "pushed_items": {"old-1": {"session": "x", "tasks": ["a"], "memories": []}},
        }
        store[hps._TOKEN_KEY_FMT.format(scope=scope)] = "placeholder-token"
    svc._write(data)
    return svc


ROWS = [
    {"session_id": "s-alpha", "client": "Acme", "project": "Alpha", "has_summary": True},
    {"session_id": "s-beta", "client": "acme", "project": "beta", "has_summary": True},
    {"session_id": "s-none", "client": "acme", "project": "", "has_summary": True},
    {"session_id": "s-raw", "client": "acme", "project": "beta", "has_summary": False},
    {"session_id": "s-other", "client": "globex", "project": "alpha", "has_summary": True},
]


def _install(monkeypatch, hub_svc, worker):
    monkeypatch.setattr(server, "svc", SimpleNamespace(
        hub_push_svc=hub_svc, hub_push_worker=worker,
        session_svc=SimpleNamespace(list_sessions=lambda: list(ROWS)),
    ))


def _sync(client, project=""):
    return asyncio.run(hub_routes.hub_sync_scope(
        hub_routes.HubScopeRequest(client=client, project=project)))


def test_project_binding_queues_only_that_projects_processed_meetings(tmp_path, monkeypatch):
    worker = _Worker()
    _install(monkeypatch, _hub_svc(tmp_path, monkeypatch, [("acme", "beta")]), worker)
    assert _sync("Acme", "Beta") == {"ok": True, "queued": 1}
    assert worker.queued == ["s-beta"]


def test_client_binding_skips_meetings_a_project_binding_claims(tmp_path, monkeypatch):
    worker = _Worker()
    hub = _hub_svc(tmp_path, monkeypatch, [("acme", ""), ("acme", "alpha")])
    _install(monkeypatch, hub, worker)
    assert _sync("acme")["queued"] == 2
    assert sorted(worker.queued) == ["s-beta", "s-none"]


def test_the_connection_set_in_settings_covers_every_client(tmp_path, monkeypatch):
    """It queued nothing: the scope of each meeting is the connection, and
    was compared with that of the client."""
    hub = _hub_svc(tmp_path, monkeypatch, [("acme", "")])
    data = hub._read()
    hub._write({hps.CONNECTION_KEY: data[hps.scope_key("acme", "")]})
    monkeypatch.setattr(hub, "_token", lambda scope, binding: "t")
    worker = _Worker()
    _install(monkeypatch, hub, worker)
    assert _sync("acme")["queued"] == 3
    assert _sync("acme", "beta")["queued"] == 1


def test_unbound_scope_is_refused(tmp_path, monkeypatch):
    worker = _Worker()
    _install(monkeypatch, _hub_svc(tmp_path, monkeypatch, [("acme", "beta")]), worker)
    with pytest.raises(HTTPException) as exc:
        _sync("globex")
    assert exc.value.status_code == 409
    assert worker.queued == []


def test_bindings_list_reports_a_count_not_the_ledger(tmp_path, monkeypatch):
    hub = _hub_svc(tmp_path, monkeypatch, [("acme", "beta")])
    entry = hub.bindings_with_token_state()[hps.scope_key("acme", "beta")]
    assert entry["pushed_count"] == 2
    assert entry["token_present"] is True
    assert "pushed_items" not in entry and "pushed_steps" not in entry


def test_bindings_file_is_read_once_however_many_meetings(tmp_path, monkeypatch):
    hub = _hub_svc(tmp_path, monkeypatch, [("acme", ""), ("acme", "alpha")])
    reads = []
    real_read = hub._read
    monkeypatch.setattr(hub, "_read", lambda *a, **k: reads.append(1) or real_read(*a, **k))
    _install(monkeypatch, hub, _Worker())
    _sync("acme")
    # One read for should_push, one for the scope map: not one per meeting.
    assert len(reads) == 2


ROWS_WITH_UNASSIGNED = ROWS + [
    {"session_id": "s-unassigned", "client": "", "project": "", "has_summary": True},
]


def _connected_svc(tmp_path, monkeypatch, *, token=True, broken=False):
    store = {}
    monkeypatch.setattr(hps.secrets, "get_secret", lambda k: store.get(k, ""))
    monkeypatch.setattr(hps.secrets, "set_secret",
                        lambda k, v: store.update({k: v}) or True)
    svc = hps.HubPushService(tmp_path)
    svc._write({hps.CONNECTION_KEY: {
        "hubUrl": "https://hub.example.com", "workspaceId": "aaaaaaaaa2",
        "workspaceName": "My workspace", "enabled": True, "broken": broken,
        "pushed_sessions": [], "pushed_items": {}, "clientProjects": {},
    }})
    if token:
        store[hps._TOKEN_KEY_FMT.format(scope=hps.CONNECTION_KEY)] = "placeholder-token"
    return svc


def test_sync_all_queues_every_processed_meeting_with_a_client(tmp_path, monkeypatch):
    worker = _Worker()
    _install(monkeypatch, _connected_svc(tmp_path, monkeypatch), worker)
    monkeypatch.setattr(server.svc.session_svc, "list_sessions",
                        lambda: list(ROWS_WITH_UNASSIGNED))
    out = asyncio.run(hub_routes.hub_sync_all())
    assert out == {"ok": True, "queued": 4, "skipped_no_client": 1}
    assert worker.queued == ["s-alpha", "s-beta", "s-none", "s-other"]


@pytest.mark.parametrize("kw", [{"token": False}, {"broken": True}])  # nosec B105 - a flag, not a password
def test_sync_all_refuses_without_a_working_connection(tmp_path, monkeypatch, kw):
    worker = _Worker()
    _install(monkeypatch, _connected_svc(tmp_path, monkeypatch, **kw), worker)
    with pytest.raises(HTTPException) as e:
        asyncio.run(hub_routes.hub_sync_all())
    assert e.value.status_code == 409 and worker.queued == []


def test_connection_status_route_is_tokenless(tmp_path, monkeypatch):
    _install(monkeypatch, _connected_svc(tmp_path, monkeypatch), _Worker())
    out = asyncio.run(hub_routes.hub_connection())
    assert out["connected"] and out["token_present"]
    assert out["workspace_id"] == "aaaaaaaaa2"
    assert "placeholder-token" not in repr(out)


def test_connect_route_turns_a_refusal_into_400(tmp_path, monkeypatch):
    svc = hps.HubPushService(tmp_path)
    _install(monkeypatch, svc, _Worker())
    with pytest.raises(HTTPException) as e:
        asyncio.run(hub_routes.hub_connect(hub_routes.HubConnectionRequest(
            hub_url="http://hub.example.com", token="x")))  # nosec B106 - synthetic
    assert e.value.status_code == 400


def test_progress_is_the_workers_and_empty_before_there_is_one(tmp_path, monkeypatch):
    worker = _Worker()
    _install(monkeypatch, _connected_svc(tmp_path, monkeypatch), worker)
    worker.start_run(["a", "b"])
    assert asyncio.run(hub_routes.hub_progress()) == {"total": 2}
    monkeypatch.setattr(server.svc, "hub_push_worker", None)
    before = asyncio.run(hub_routes.hub_progress())
    assert before["total"] == 0 and before["finished_at"] is None


def test_a_meeting_that_may_not_be_sent_is_not_counted_as_sent(tmp_path, monkeypatch):
    """The token was rejected halfway: the rest did not go either."""
    hub = _connected_svc(tmp_path, monkeypatch, broken=True)
    session = SimpleNamespace(
        summary="x", action_items_struct=[], decisions_struct=[],
        client="Acme", project="")
    services = SimpleNamespace(
        hub_push_svc=hub,
        session_svc=SimpleNamespace(load_full=lambda sid: session))
    said = server.Services._push_to_hub(services, "A")
    assert "rejected the access token" in said
