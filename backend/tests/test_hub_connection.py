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
            # The hub lists active projects only, unless asked for all.
            return _rpc_ok("\n".join(
                line for line in self.projects
                if args.get("include_archived") or "(active)" in line))
        if name == "upsert_project":
            pid = f"P-{self.next_id}"
            self.next_id += 1
            self.projects.append(f"- **{pid}** {args['name']} (active)")
            return _rpc_ok("Project saved.")
        if "project_id" in args and not any(
                f"**{args['project_id']}**" in line for line in self.projects):
            return _rpc_tool_error(f"Project {args['project_id']} not found")
        return _rpc_ok("Saved OK")

    def delete_project(self, project_id):
        self.projects = [
            line for line in self.projects if f"**{project_id}**" not in line]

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


def test_a_project_deleted_on_the_hub_is_replaced_in_the_same_push(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_sample_session("S1"))
    hub.delete_project("P-41")
    hub.calls.clear()

    result = svc.push_session(_sample_session("S2"))

    assert result["session_pushed"] and result["tasks_created"] == 1
    assert [c["project_id"] for c in svc.connection_status()["clients"]] == ["P-42"]
    # The new project has nothing of an earlier meeting either.
    again = svc.push_session(_sample_session("S1"))
    assert again["session_pushed"] and again["tasks_created"] == 1


def test_a_meeting_the_hub_refuses_does_not_cost_the_client_its_project(
        svc, hub, monkeypatch):
    """A client bound to a project with another name. Looked up again by
    the client's name after any refusal, it moved to a new, empty one."""
    svc.connect(hub_url=HUB, token=TOKEN)
    svc._remember_client_project("acme", "P-37", "Engagements")
    real = StubHub.__call__

    def refuse(self, req, timeout=None):
        name = json.loads(req.data)["params"]["name"]
        if name == "record_session":
            return _rpc_tool_error("goal is too long")
        return real(self, req, timeout)
    monkeypatch.setattr(StubHub, "__call__", refuse)

    with pytest.raises(hps.HubPermanent, match="too long"):
        svc.push_session(_sample_session("S1"))
    assert "upsert_project" not in hub.names()
    assert svc.connection_status()["clients"][0]["project_id"] == "P-37"


@pytest.mark.parametrize("status", ["paused", "archived"])
def test_a_paused_or_archived_project_is_not_doubled(svc, hub, status):
    hub.projects.append(f"- **P-7** Acme ({status})")
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_sample_session("S1"))
    assert "upsert_project" not in hub.names()
    assert svc.connection_status()["clients"][0]["project_id"] == "P-7"


def test_an_active_project_is_preferred_to_an_archived_one():
    assert _parse_projects(
        "- **P-2** Acme (archived)\n- **P-9** Acme (paused)\n"
        "- **P-5** Acme (active)")[0] == ("P-5", "Acme")


# ── One client, one project ─────────────────────────────────────────

def _push_as(svc, client, sid):
    session = _sample_session(sid)
    session.client = client
    svc.push_session(session)
    entry = hps._client_project(_data(svc)[CONNECTION_KEY], client.lower(), client)
    return entry["projectId"]


@pytest.mark.parametrize("one, other", [
    ("Acme Corp", "Acme & Corp"), ("Globex/West", "Globex West"),
    ("Zürich", "Z_rich"), ("北京", "東京")])
def test_clients_with_similar_names_have_their_own_projects(
        tmp_path, hub, one, other):
    svc = HubPushService(tmp_path)
    svc.connect(hub_url=HUB, token=TOKEN)
    assert _push_as(svc, one, "S1") != _push_as(svc, other, "S2")
    assert svc.pull_project_context(one.lower()) == "Saved OK"
    pulled = [c[1]["project_id"] for c in hub.calls if c[0] == "get_context"]
    svc.pull_project_context(other.lower())
    pulled += [c[1]["project_id"] for c in hub.calls if c[0] == "get_context"][1:]
    assert len(set(pulled)) == 2, "neither reads what is kept for the other"


def test_projects_kept_by_2_91_are_still_used_by_their_own_client(tmp_path, hub):
    svc = HubPushService(tmp_path)
    svc.connect(hub_url=HUB, token=TOKEN)
    hub.projects += ["- **P-8** Acme Corp (active)"]
    data = _data(svc)
    data[CONNECTION_KEY]["clientProjects"] = {
        "acme_corp": {"projectId": "P-8", "projectName": "Acme Corp"},
        "globex_west": {"projectId": "P-37", "projectName": "Engagements"}}
    svc._write(data)
    assert _push_as(svc, "Acme Corp", "S1") == "P-8"
    assert _push_as(svc, "Globex West", "S2") == "P-37", "bound by hand"
    assert _push_as(svc, "Acme & Corp", "S3") not in ("P-8", "P-37")


def test_a_renamed_client_keeps_its_project(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_sample_session("S1"))
    svc.client_renamed("Acme", "Acme Holding")
    hub.calls.clear()

    session = _sample_session("S1")
    session.client = "Acme Holding"
    assert svc.push_session(session)["skipped"] is True
    assert hub.calls == []


def test_a_client_merged_into_another_uses_its_project(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_sample_session("S1"))
    globex = _push_as(svc, "Globex", "S2")
    svc.client_renamed("Acme", "Globex")

    session = _sample_session("S1")
    session.client = "Globex"
    assert svc.push_session(session)["session_pushed"] is True
    assert [c["project_id"] for c in svc.connection_status()["clients"]] == [globex]


def test_a_deleted_client_leaves_no_entry(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_sample_session("S1"))
    svc.client_deleted("Acme")
    assert svc.connection_status()["clients"] == []


def test_a_meeting_moved_to_another_client_is_sent_there(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    session = _sample_session("S1")
    svc.push_session(session)
    session.client = "Globex"
    result = svc.push_session(session)
    assert (result["session_pushed"], result["tasks_created"],
            result["memories_created"]) == (True, 1, 1)
    session.client = "Acme"
    assert svc.push_session(session)["skipped"] is True, "Acme's has it already"


@pytest.mark.parametrize("projects, expected", [
    ({"rollout": "P-37", "phase 2": "P-37"}, "P-37"),
    ({"rollout": "P-37", "phase 2": "P-4"}, None)])
def test_project_bindings_of_2_90_give_the_client_its_project(
        svc, hub, projects, expected):
    svc._write({hps.scope_key("acme", project): {
        "client": "acme", "project": project, "hubUrl": HUB,
        "workspaceId": PERSONAL, "projectId": pid, "projectName": "Engagements",
        "enabled": True, "broken": False,
        "pushed_steps": {f"S-{project[:2]}": {"session": True, "tasks": []}},
    } for project, pid in projects.items()})
    status = svc.connect(hub_url=HUB, token=TOKEN)
    assert [c["project_id"] for c in status["clients"]] == (
        [expected] if expected else [])
    assert len(_data(svc)[CONNECTION_KEY]["pushed_steps"]) == 2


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

    # Re-processed later with a new action item: only that item goes, to
    # P-37. (This hub lists no record that could be corrected.)
    session.action_items_struct.append(
        ActionItem(text="Confirm carrier port date", owner="Bo Noh", status="open"))
    svc.push_session(session)
    assert hub.names()[-1] == "create_task"
    assert "record_session" not in hub.names()
    assert hub.calls[-1][1]["project_id"] == "P-37"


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


# ── Meetings and clients that move ───────────────────────────────────

def _meeting(sid, client):
    session = _sample_session()
    session.session_id, session.client, session.project = sid, client, ""
    return session


def _as_2_91_left_it(svc, sent, projects):
    """The bindings file as 2.91 wrote it: which meetings were sent, not
    where to."""
    data = _data(svc)
    data[CONNECTION_KEY].update(
        pushed_sessions=list(sent), pushed_items={}, pushed_steps={},
        clientProjects={k: {"projectId": pid, "projectName": k}
                        for k, pid in projects.items()})
    svc._path.write_text(json.dumps(data))


@pytest.mark.parametrize("globex_has_project", [True, False])
def test_a_meeting_moved_after_the_update_reaches_its_new_client(
        svc, hub, globex_has_project):
    svc.connect(hub_url=HUB, token=TOKEN)
    projects = {"acme": "P-1"}
    if globex_has_project:
        projects["globex"] = "P-37"
    _as_2_91_left_it(svc, ["S1", "S2"], projects)
    assert svc.has_old_notes()
    svc.place_old_notes({"S1": "Acme", "S2": "Acme"})
    assert not svc.has_old_notes()
    hub.calls.clear()

    assert svc.push_session(_meeting("S1", "Acme"))["skipped"]
    assert hub.calls == []
    for sid in ("S1", "S2"):    # the second finds the project there already
        assert svc.push_session(_meeting(sid, "Globex"))["session_pushed"]
        assert svc.push_session(_meeting(sid, "Globex"), force=True)["skipped"]


def test_notes_folded_in_from_2_90_know_their_project(svc, hub):
    svc._path.write_text(json.dumps({"acme": {
        "client": "acme", "project": "", "hubUrl": HUB,
        "workspaceId": PERSONAL, "projectId": "P-37", "enabled": True,
        "projectName": "Engagements", "pushed_sessions": ["S1"]}}))
    svc.connect(hub_url=HUB, token=TOKEN)
    assert svc.push_session(_meeting("S1", "Acme"))["skipped"]
    assert svc.push_session(_meeting("S1", "Globex"))["session_pushed"]


def test_a_new_client_with_a_renamed_ones_old_name_gets_its_own_project(
        tmp_path, hub):
    svc = HubPushService(tmp_path)
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    svc.client_renamed("Acme", "Zorg")
    svc.push_session(_meeting("S2", "Acme"))
    svc.push_session(_meeting("S3", "Zorg"))

    kept = _data(svc)[CONNECTION_KEY]["clientProjects"]
    assert kept["zorg"]["projectId"] == "P-41"
    assert kept["acme"] == {"projectId": "P-42", "projectName": "Acme (2)"}
    assert [args["project_id"] for name, args, _ in hub.calls
            if name == "record_session"] == ["P-41", "P-42", "P-41"]


def test_deleting_a_client_leaves_another_on_the_shared_project(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    _as_2_91_left_it(svc, [], {"acme": "P-37", "globex": "P-37"})
    data = _data(svc)       # one entry, as folding in 2.90's leaves it
    for entry in data[CONNECTION_KEY]["clientProjects"].values():
        entry["projectName"] = "Work"
    svc._path.write_text(json.dumps(data))
    svc.client_deleted("Acme")
    assert list(_data(svc)[CONNECTION_KEY]["clientProjects"]) == ["globex"]


@pytest.mark.parametrize("listing", [
    ["- **P-1** Hub Notes (active)", "- **P-37** Acme (completed)"],
    ["Something else entirely"], []])
def test_an_unclear_project_list_does_not_mean_the_project_is_gone(
        svc, hub, monkeypatch, listing):
    svc.connect(hub_url=HUB, token=TOKEN)
    _as_2_91_left_it(svc, [], {"acme": "P-37"})
    real = hub.__call__

    def refuse(req, timeout=None):
        params = json.loads(req.data)["params"]
        if params["name"] != "use_tool":
            return _rpc_tool_error("The hub refuses this")
        hub.projects = listing
        return real(req, timeout)
    monkeypatch.setattr(hps, "_open_url", refuse)
    with pytest.raises(hps.HubPermanent):
        svc.push_session(_meeting("S1", "Acme"))
    assert "upsert_project" not in hub.names()


def test_nothing_is_sent_when_it_could_not_be_noted(svc, hub, monkeypatch):
    svc.connect(hub_url=HUB, token=TOKEN)

    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(svc._ledger, "save", full)
    with pytest.raises(hps.HubPermanent, match="could not note"):
        svc.push_session(_meeting("S1", "Acme"))
    assert "record_session" not in hub.names()


def test_a_reply_that_never_ends_is_given_up(monkeypatch):
    class Endless:
        headers = {"Content-Type": "text/event-stream"}

        def __iter__(self):
            while True:
                now[0] += 1
                yield b": ping\n"
    now = [0.0]
    monkeypatch.setattr(hps.time, "monotonic", lambda: now[0])
    with pytest.raises(TimeoutError):
        hps._read_reply(Endless(), 1, 30)
    assert now[0] < 40


def test_reading_context_waits_only_briefly(svc, hub, monkeypatch):
    svc.connect(hub_url=HUB, token=TOKEN)
    _as_2_91_left_it(svc, [], {"acme": "P-999"})
    waits = []
    real = hub.__call__

    def noted(req, timeout=None):
        waits.append(timeout)
        return real(req, timeout)
    monkeypatch.setattr(hps, "_open_url", noted)
    assert svc.pull_project_context("Acme") == ""
    assert len(waits) == 2 and max(waits) == hps._PULL_TIMEOUT_S


def test_the_only_project_deleted_on_the_hub_is_made_again(svc, hub):
    hub.projects.clear()
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    hub.delete_project("P-41")
    for sid in ("S2", "S3"):
        assert svc.push_session(_meeting(sid, "Acme"))["session_pushed"]
    assert _data(svc)[CONNECTION_KEY]["clientProjects"]["acme"]["projectId"] == "P-42"


def test_a_note_is_not_placed_where_the_client_is_unknown(svc, hub):
    """No project is kept for the client, or it was renamed while the notes
    were being placed. The meeting must not go to the same project twice."""
    svc.connect(hub_url=HUB, token=TOKEN)
    hub.projects.append("- **P-12** Acme (active)")
    _as_2_91_left_it(svc, ["S1"], {})
    svc.place_old_notes({"S1": "Acme"})
    assert svc.push_session(_meeting("S1", "Acme"))["skipped"]


def test_a_meeting_moved_away_and_back_is_not_sent_again(svc, hub):
    svc.connect(hub_url=HUB, token=TOKEN)
    _as_2_91_left_it(svc, ["S1"], {"acme": "P-1", "globex": "P-37"})
    svc.place_old_notes({"S1": "Acme"})
    assert svc.push_session(_meeting("S1", "Globex"))["session_pushed"]
    assert svc.push_session(_meeting("S1", "Acme"))["skipped"]
