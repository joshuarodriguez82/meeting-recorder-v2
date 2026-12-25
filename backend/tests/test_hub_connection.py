"""One Context Hub connection in Settings serves every client.

The hub address, personal access token and personal workspace are set
once. Each client's meetings go to the hub project named after the
client: an existing active project with that name, else a new one
created on the client's first push. Nothing is set per client.

The list_workspaces and list_projects reply texts below are copied from
the hub's own replies (2026-12-20) with ids, names and repositories
replaced by placeholders. The upsert_project reply text is not relied
on: after creating a project the service lists the projects again and
takes the new one by name.
"""

import json

import pytest

from _app_import import _stub_optional_modules

_stub_optional_modules()

from models.extraction import ActionItem  # noqa: E402
from services import hub_push_service as hps  # noqa: E402
from services.hub_push_service import (  # noqa: E402
    CONNECTION_KEY,
    HubPushService,
    _parse_projects,
)
from test_hub_push import TOKEN, FakeSecrets, _rpc_ok, _rpc_tool_error, _sample_session  # noqa: E402

HUB = "https://hub.example.com"
PERSONAL = "aaaaaaaaa2"
SHARED = "bbbbbbbbb3"

LIST_WORKSPACES = json.dumps({"items": [
    {"id": SHARED, "name": "Acme Team", "description": "", "kind": "shared",
     "visibility": "members", "ownerSub": "00000000-0000-0000-0000-000000000001",
     "hidden": False, "version": 1, "createdAt": "2026-12-08T15:32:13.264Z",
     "updatedAt": "2026-12-08T15:32:13.264Z", "role": "owner"},
    {"id": PERSONAL, "name": "My workspace", "description": "", "kind": "personal",
     "visibility": "private", "ownerSub": "00000000-0000-0000-0000-000000000001",
     "hidden": False, "version": 1, "createdAt": "2026-12-08T12:06:14.824Z",
     "updatedAt": "2026-12-08T12:06:14.824Z", "role": "owner"},
]})

PROJECT_LINES = [
    "- **P-1** Hub Notes (active) | repos: github.com/example/hub-notes",
    "- **P-4** Initech Platform (private notes) (active) | repos: github.com/example/a, github.com/example/b",
    "- **P-37** Engagements (active)",
]


class StubHub:
    """Answers the hub tools the connection uses, and records each call."""

    def __init__(self):
        self.projects = list(PROJECT_LINES)
        self.calls = []
        self.next_id = 41
        self.reject_token = False

    def __call__(self, req, timeout=None):
        payload = json.loads(req.data.decode("utf-8"))
        params = payload["params"]
        name, args = params["name"], params["arguments"]
        if name == "use_tool":
            name, args = args["name"], args.get("arguments") or {}
        self.calls.append((name, args, dict(req.header_items())))
        if self.reject_token:
            from test_hub_push import FakeResponse
            return FakeResponse(401, {"error": "unauthorized"})
        if name == "list_workspaces":
            return _rpc_ok(LIST_WORKSPACES)
        if name == "list_projects":
            return _rpc_ok("\n".join(self.projects))
        if name == "upsert_project":
            pid = f"P-{self.next_id}"
            self.next_id += 1
            self.projects.append(f"- **{pid}** {args['name']} (active)")
            return _rpc_ok("Project saved.")
        return _rpc_ok("Saved OK")

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def hub(monkeypatch):
    stub = StubHub()
    monkeypatch.setattr(hps, "_open_url", stub)
    fake = FakeSecrets()
    monkeypatch.setattr(hps.secrets, "set_secret", fake.set_secret)
    monkeypatch.setattr(hps.secrets, "get_secret", fake.get_secret)
    stub.secrets = fake
    return stub


@pytest.fixture
def svc(tmp_path, hub):
    return HubPushService(tmp_path, client_label=lambda key: "Acme" if key == "acme" else "")


def _data(svc):
    return json.loads(svc._path.read_text())


def test_project_lines_parse_with_private_notes_and_repos():
    assert _parse_projects("\n".join(PROJECT_LINES)) == [
        ("P-1", "Hub Notes"), ("P-4", "Initech Platform"), ("P-37", "Engagements"),
    ]


def test_connect_finds_the_personal_workspace_when_none_is_given(svc, hub):
    status = svc.connect(hub_url=HUB + "/", token=TOKEN)

    assert status["connected"] and status["token_present"]
    assert status["workspace_id"] == PERSONAL
    assert status["workspace_name"] == "My workspace"
    assert status["hub_url"] == HUB
    # The token is in the keychain, never in the file.
    assert TOKEN not in svc._path.read_text()
    assert hps.secrets.get_token(
        f"context_hub_token::{CONNECTION_KEY}", HUB) == TOKEN


def test_connect_refuses_a_shared_workspace(svc, hub):
    with pytest.raises(ValueError, match="shared"):
        svc.connect(hub_url=HUB, token=TOKEN, workspace_id=SHARED)
    assert not svc._path.exists()


def test_connect_refuses_an_unknown_workspace_and_a_rejected_token(svc, hub):
    with pytest.raises(ValueError, match="not one of your"):
        svc.connect(hub_url=HUB, token=TOKEN, workspace_id="ccccccccc4")
    hub.reject_token = True
    with pytest.raises(ValueError, match="rejected"):
        svc.connect(hub_url=HUB, token=TOKEN)
    assert svc.connection_status()["connected"] is False


def test_reconnect_with_blank_token_keeps_the_saved_one(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    status = svc.connect(hub_url=HUB, token="")  # nosec B106 - blank keeps the saved token
    assert status["token_present"]
    with pytest.raises(ValueError, match="token is required"):
        svc.connect(hub_url="https://other.example.com", token="")  # nosec B106 - blank token


def test_every_client_goes_through_the_one_connection(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    assert svc.should_push("acme", "contact center")
    assert svc.should_push("globex", "")
    # A meeting without a client has no project to go to.
    assert not svc.should_push("", "")


def test_first_push_creates_the_client_project_then_reuses_it(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    hub.calls.clear()

    svc.push_session(_sample_session("S1"))

    assert hub.names()[:3] == ["list_projects", "upsert_project", "list_projects"]
    created = next(c for c in hub.calls if c[0] == "upsert_project")[1]
    assert created["name"] == "Acme" and created["workspace_id"] == PERSONAL
    record = next(c for c in hub.calls if c[0] == "record_session")[1]
    assert record["project_id"] == "P-41"
    assert record["workspace_id"] == PERSONAL
    # The hub project is the client; the recorder project goes in the goal.
    assert record["goal"] == "Meeting (Contact Center): Acme Cutover Readiness"
    task = next(c for c in hub.calls if c[0] == "create_task")[1]
    assert task["project_id"] == "P-41"
    assert task["description"].startswith("Project: Contact Center")
    assert all(c[2].get("Authorization") == f"Bearer {TOKEN}" for c in hub.calls)

    hub.calls.clear()
    svc.push_session(_sample_session("S2"))
    assert "upsert_project" not in hub.names()
    assert "list_projects" not in hub.names()
    assert svc.connection_status()["clients"] == [
        {"client": "acme", "project_id": "P-41", "project_name": "Acme"},
    ]


def test_an_existing_project_with_the_client_name_is_used(svc, hub):
    hub.projects.append("- **P-12** acme (active)")
    svc.connect(hub_url=HUB, token=TOKEN)
    hub.calls.clear()

    svc.push_session(_sample_session("S1"))

    assert "upsert_project" not in hub.names()
    record = next(c for c in hub.calls if c[0] == "record_session")[1]
    assert record["project_id"] == "P-12"


def test_a_project_the_hub_lost_is_looked_up_again(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_sample_session("S1"))

    def gone(req, timeout=None):
        return _rpc_tool_error("Project P-41 not found")

    original = hps._open_url
    hps._open_url = gone
    try:
        session = _sample_session("S2")
        with pytest.raises(hps.HubPermanent):
            svc.push_session(session)
    finally:
        hps._open_url = original
    assert svc.connection_status()["clients"] == []


def test_meetings_pushed_by_2_90_bindings_are_not_sent_again(svc, hub, tmp_path):
    # A client bound per client in 2.90.0, pushed once.
    svc._write({hps.scope_key("acme"): {
        "client": "acme", "project": "", "hubUrl": HUB,
        "workspaceId": PERSONAL, "projectId": "P-37", "projectName": "Engagements",
        "enabled": True, "broken": False, "pushed_sessions": ["S1"],
    }})
    hub.secrets.set_secret(f"context_hub_token::{hps.scope_key('acme')}", TOKEN)

    status = svc.connect(hub_url=HUB, token=TOKEN)

    # The 2.90 binding is folded in: its project, its ledger, no stray token.
    assert status["legacy_bindings"] == 0
    assert status["clients"] == [
        {"client": "acme", "project_id": "P-37", "project_name": "Engagements"},
    ]
    assert status["pushed_count"] == 1
    assert not hub.secrets.get_secret(f"context_hub_token::{hps.scope_key('acme')}")

    hub.calls.clear()
    session = _sample_session("S1")
    assert svc.push_session(session, force=True)["skipped"] is True
    assert hub.calls == []

    # Re-processed later with a new action item: only that item goes, to P-37.
    session.action_items_struct.append(
        ActionItem(text="Confirm carrier port date", owner="Bo Noh", status="open"))
    svc.push_session(session)
    assert hub.names() == ["create_task"]
    assert hub.calls[0][1]["project_id"] == "P-37"


def test_disconnect_removes_the_connection_and_token(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    assert svc.disconnect() is True
    assert svc.connection_status()["connected"] is False
    assert not hub.secrets.get_secret(f"context_hub_token::{CONNECTION_KEY}")
    assert not svc.should_push("acme", "")


def test_context_pull_never_creates_a_project(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    hub.calls.clear()
    assert svc.pull_project_context("globex", "") == ""
    assert "upsert_project" not in hub.names()
    # The miss is cached: a second read does not list projects again.
    hub.calls.clear()
    assert svc.pull_project_context("globex", "") == ""
    assert hub.calls == []


def test_context_pull_reads_the_client_project(svc, hub):
    hub.projects.append("- **P-12** Acme (active)")
    svc.connect(hub_url=HUB, token=TOKEN)
    hub.calls.clear()
    svc.pull_project_context("acme", "")
    ctx = next(c for c in hub.calls if c[0] == "get_context")[1]
    assert ctx == {"workspace_id": PERSONAL, "project_id": "P-12"}
