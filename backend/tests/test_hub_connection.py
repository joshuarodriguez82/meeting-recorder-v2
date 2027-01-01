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
import re
import threading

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
from test_hub_push import TOKEN, FakeSecrets, _rpc_ok, _rpc_tool_error, _sample_session, day_of_the_sample  # noqa: E402,F401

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
        self.refuse = set()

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
            # The hub lists active projects only, unless asked for all,
            # and in either case only the 25 newest (seen 2026-12-26).
            rows = [line for line in self.projects
                    if args.get("include_archived") or "(active)" in line]
            rows.sort(key=self._number, reverse=True)
            return _rpc_ok("\n".join(rows[:25]) or "No projects found.")
        if name == "get_context" and "query" in args:
            return _rpc_ok(self._context(args["query"]))
        if name == "get_context" and args["project_id"] in self._ids():
            return _rpc_ok(self._opened(args["project_id"]))
        if name == "list_sessions":     # no error for an unknown project
            return _rpc_ok(json.dumps({"items": []}))
        if name == "upsert_project":
            pid = f"P-{self.next_id}"
            self.next_id += 1
            self.projects.append(f"- **{pid}** {args['name']} (active)")
            return _rpc_ok("Project saved.")
        if "project_id" in args and not any(
                f"**{args['project_id']}**" in line for line in self.projects):
            return _rpc_tool_error(
                f"Not found: No project {args['project_id']} in workspace "
                f"{args['workspace_id']} that you can read.")
        if name in self.refuse:
            return _rpc_tool_error("Invalid input: the hub refuses this")
        return _rpc_ok("Saved OK")

    @staticmethod
    def _number(line):
        found = re.search(r"\*\*P-(\d+)\*\*", line)
        return int(found.group(1)) if found else 0

    def _ids(self):
        return {pid: (name, line) for line in self.projects
                for pid, name in hps._parse_projects(line)}

    def _opened(self, pid):
        name, line = self._ids()[pid]
        status = re.search(r"\((\w+)\)(?: \||$)", line).group(1)
        return json.dumps({
            "markdown": f"Workspace: My workspace (`{PERSONAL}`) | personal | "
                        f"role: owner\n# {name} (My workspace/{pid})\nRepo: "
                        f"none | Status: {status} | Brief updated: 2026-12-26"
                        "\n\n## About\n# Acme (My workspace/P-7)",
            "matched": True, "wsId": PERSONAL, "projectId": pid})

    def _context(self, query):
        """The hub's three answers to a project's name, 2026-12-26: it
        opens the only one with that name or the only one that is close,
        lists several (the 10 newest), or finds none and lists recent
        ones."""
        ids = {pid: name for pid, (name, _) in self._ids().items()}
        same = [p for p, n in ids.items() if n.lower() == query.lower()]
        near = [p for p, n in ids.items() if query.lower() in n.lower()]
        for hits in (same, near):
            if len(hits) == 1:
                return self._opened(hits[0])
        rows = "\n".join(f"- My workspace/{p} {ids[p]} (workspace {PERSONAL})"
                         for p in (sorted(near, key=hps._project_number)[:-11:-1]
                                   or list(ids)[:5]))
        return json.dumps({"matched": False, "markdown": (
            f'# Several projects match "{query}"\nNo project has exactly that '
            "name, so none was opened. Call get_context with project_id "
            f"(qualified as workspace/P-n) for one of these:\n\n{rows}"
            if near else
            "# No project found\nNo project was given and none matched.\n\n"
            f"Your recent projects:\n{rows}")
            + "\n\n## Rules (always follow)\n- [everywhere] Be brief"})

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

    assert hub.names()[:4] == [
        "list_projects", "get_context", "upsert_project", "list_projects"]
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
    assert '"projectId": "P-41"' in svc.pull_project_context(one.lower())
    pulled = [c[1]["project_id"] for c in hub.calls
              if c[0] == "get_context" and "project_id" in c[1]]
    svc.pull_project_context(other.lower())
    pulled += [c[1]["project_id"] for c in hub.calls
               if c[0] == "get_context" and "project_id" in c[1]][1:]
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
    assert (result["session_pushed"], result["tasks_created"]) == (True, 1)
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
    assert set(hub.names()) <= {"get_context"}      # looks, sends nothing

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
    assert set(hub.names()) <= {"get_context"}      # looks, sends nothing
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


@pytest.mark.parametrize("answer", [
    "Something else entirely", "Not found", "Not found: No project P-370",
    "Invalid input: P-37"])
def test_an_unclear_answer_does_not_mean_the_project_is_gone(
        svc, hub, monkeypatch, answer):
    svc.connect(hub_url=HUB, token=TOKEN)
    _as_2_91_left_it(svc, [], {"acme": "P-37"})
    real = hub.__call__

    def refuse(req, timeout=None):
        params = json.loads(req.data)["params"]
        if params["name"] == "record_session":
            return _rpc_tool_error("The hub refuses this")
        if params["arguments"].get("name") == "get_project_brief":
            return _rpc_tool_error(answer)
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


# ── More projects than the hub lists ────────────────────────────────


def _crowd(hub, own="- **P-40** Acme (active)"):
    """Acme's project, and 30 newer ones that push it off the list."""
    hub.projects += [own] + [f"- **P-{n}** Client {n} (active)"
                             for n in range(50, 80)]
    hub.next_id = 90


def test_a_refusal_does_not_replace_a_project_too_old_to_be_listed(svc, hub):
    _crowd(hub)
    svc.connect(hub_url=HUB, token=TOKEN)
    _as_2_91_left_it(svc, [], {"acme": "P-40"})
    hub.refuse = {"record_session"}
    with pytest.raises(hps.HubPermanent, match="refuses"):
        svc.push_session(_meeting("S1", "Acme"))
    assert "upsert_project" not in hub.names()
    kept = _data(svc)[CONNECTION_KEY]["clientProjects"]
    assert kept["acme"]["projectId"] == "P-40"


def test_a_project_too_old_to_be_listed_is_found_by_its_name(svc, hub):
    _crowd(hub, "- **P-40** Acme (private notes) (active)")
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    assert "upsert_project" not in hub.names()
    svc.push_session(_meeting("S2", "Nobody Yet"))
    assert [a["project_id"] for n, a, _ in hub.calls
            if n == "record_session"] == ["P-40", "P-90"]


def test_no_project_is_created_when_the_name_could_not_be_looked_up(
        svc, hub, monkeypatch):
    _crowd(hub)
    svc.connect(hub_url=HUB, token=TOKEN)
    real = hub.__call__

    def no_answer(req, timeout=None):
        if json.loads(req.data)["params"]["name"] == "get_context":
            raise OSError("timed out")
        return real(req, timeout)
    monkeypatch.setattr(hps, "_open_url", no_answer)
    with pytest.raises(hps.HubTransient):
        svc.push_session(_meeting("S1", "Acme"))
    assert "upsert_project" not in hub.names()


def _with_a_second_project(svc, tmp_path, hub, first="active"):
    """As 2.92.1 left it, 2026-12-26: S1 went to P-40, then the client was put on a
    new project of the same name, and S1 went there as well."""
    _crowd(hub, f"- **P-40** Acme ({first})")
    svc.connect(hub_url=HUB, token=TOKEN)
    _as_2_91_left_it(svc, [], {"acme": "P-40"})
    svc.push_session(_meeting("S1", "Acme"))
    hub.projects.append("- **P-88** Acme (active)")
    _as_2_91_left_it(svc, [], {"acme": "P-88"})
    svc._settled.add("P-88")    # 2.92.1 did not look for an older one
    svc.push_session(_meeting("S1", "Acme"))
    assert _sent_to(hub) == ["P-40", "P-88"]
    hub.calls.clear()
    return HubPushService(tmp_path)


def _sent_to(hub):
    return [a["project_id"] for n, a, _ in hub.calls if n == "record_session"]


@pytest.mark.parametrize("second_deleted", [False, True])
def test_a_client_goes_back_to_its_first_project(
        svc, tmp_path, hub, second_deleted):
    after_update = _with_a_second_project(svc, tmp_path, hub)
    if second_deleted:
        hub.delete_project("P-88")
    for sid in ("S1", "S2", "S3"):
        after_update.push_session(_meeting(sid, "Acme"))
    kept = _data(after_update)[CONNECTION_KEY]["clientProjects"]
    assert kept["acme"]["projectId"] == "P-40"
    # S1 is there already. Only the first meeting asks about the name.
    assert _sent_to(hub) == ["P-40", "P-40"]
    assert len([a for n, a, _ in hub.calls
                if n == "get_context" and "query" in a]) == 1
    assert "upsert_project" not in hub.names()


def test_a_client_stays_when_the_older_project_is_archived(svc, tmp_path, hub):
    after_update = _with_a_second_project(svc, tmp_path, hub, "archived")
    after_update.push_session(_meeting("S2", "Acme"))
    assert _sent_to(hub) == ["P-88"]


def test_a_client_does_not_take_the_older_project_of_another(
        svc, tmp_path, hub):
    after_update = _with_a_second_project(svc, tmp_path, hub)
    data = _data(svc)
    data[CONNECTION_KEY]["clientProjects"]["zorg"] = {
        "projectId": "P-40", "projectName": "Acme"}
    svc._path.write_text(json.dumps(data))
    after_update.push_session(_meeting("S2", "Acme"))
    assert _sent_to(hub) == ["P-88"]


def test_the_oldest_of_several_projects_with_the_name_is_used(svc, hub):
    _crowd(hub)
    hub.projects += ["- **P-38** Acme (archived)", "- **P-85** Acme (active)",
                     "- **P-39** Acme Labs (active)"]
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    assert _sent_to(hub) == ["P-40"]


def test_a_name_that_is_only_close_is_another_project(svc, hub):
    _crowd(hub, "- **P-40** Acme Labs (active)")
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    assert _sent_to(hub) == ["P-90"]


@pytest.mark.parametrize("answer", [
    "Something else entirely", "", "[1]", '{"markdown": 5}',
    "# Acme (My workspace/P-40)"])      # does not say which workspace
def test_an_answer_that_is_not_understood_creates_no_project(
        svc, hub, monkeypatch, answer):
    _crowd(hub)
    svc.connect(hub_url=HUB, token=TOKEN)
    monkeypatch.setattr(hub, "_context", lambda query: answer)
    with pytest.raises(hps.HubPermanent, match="not understood"):
        svc.push_session(_meeting("S1", "Acme"))
    assert "upsert_project" not in hub.names()


def test_a_project_of_another_workspace_is_not_used():
    text = (f"# Several projects match \"Acme\"\n\n- Team/P-3 Acme (workspace "
            f"{SHARED})\n- My workspace/P-9 Acme (workspace {PERSONAL})")
    assert hps._parse_named(text, None, PERSONAL, "acme") == ["P-9"]


def test_a_listed_project_that_cannot_be_read_does_not_hide_an_older_one(
        svc, hub):
    _crowd(hub)
    hub.projects.append("- **P-88** Two\nlines (active)")
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    assert _sent_to(hub) == ["P-40"]


def test_a_workspace_name_with_brackets_is_understood():
    text = (f"Workspace: My (work) space (`{PERSONAL}`) | personal\n"
            "# Acme (EMEA) (My (work) space/P-40)\nRepo: none")
    assert hps._parse_named(text, None, PERSONAL, "Acme (EMEA)") == ["P-40"]
    assert hps._parse_named(text, None, PERSONAL, "Acme") == []
    assert hps._parse_named(text, None, SHARED, "Acme (EMEA)") == []


def test_nothing_is_sent_while_the_right_project_is_not_known(
        svc, tmp_path, hub, monkeypatch):
    after_update = _with_a_second_project(svc, tmp_path, hub)
    lost = {"n": 1}
    real = hub.__call__

    def once(req, timeout=None):
        if lost["n"] and json.loads(req.data)["params"]["name"] == "get_context":
            lost["n"] = 0
            raise OSError("timed out")
        return real(req, timeout)
    monkeypatch.setattr(hps, "_open_url", once)
    with pytest.raises(hps.HubTransient):
        after_update.push_session(_meeting("S2", "Acme"))
    assert _sent_to(hub) == []
    assert "waiting" in after_update.connection_status()["last_push_result"]
    after_update.push_session(_meeting("S2", "Acme"))
    assert _sent_to(hub) == ["P-40"]


def test_a_project_that_was_never_sent_anything_is_not_the_original(svc, hub):
    """The older one of the same name is about something else."""
    _crowd(hub, "- **P-40** Meetings (active)")
    hub.projects.append("- **P-88** Meetings (active)")
    svc.connect(hub_url=HUB, token=TOKEN)
    _as_2_91_left_it(svc, [], {"acme": "P-88"})
    data = _data(svc)
    data[CONNECTION_KEY]["clientProjects"]["acme"]["projectName"] = "Meetings"
    svc._path.write_text(json.dumps(data))
    svc.push_session(_meeting("S1", "Acme"))
    assert _sent_to(hub) == ["P-88"]


@pytest.mark.parametrize("change, left", [
    (lambda s: s.client_deleted("Acme"), {}),
    (lambda s: s.client_renamed("Acme", "Globex"), {"globex": "P-88"})])
def test_a_client_changed_during_the_lookup_stays_changed(
        svc, tmp_path, hub, monkeypatch, change, left):
    after_update = _with_a_second_project(svc, tmp_path, hub)
    real = hub._context

    def meanwhile(query):
        change(after_update)
        return real(query)
    monkeypatch.setattr(hub, "_context", meanwhile)
    with pytest.raises(hps.HubTransient):
        after_update.push_session(_meeting("S2", "Acme"))
    kept = _data(after_update)[CONNECTION_KEY]["clientProjects"]
    assert {k: v["projectId"] for k, v in kept.items()} == left


def test_a_numbered_project_whose_creation_was_not_confirmed_is_used(
        tmp_path, hub):
    svc = HubPushService(tmp_path)
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    svc.client_renamed("Acme", "Zorg")
    hub.projects.append("- **P-60** Acme (2) (active)")
    svc.push_session(_meeting("S2", "Acme"))
    assert _sent_to(hub) == ["P-41", "P-60"]


@pytest.mark.parametrize("leaves", [
    lambda s: s.client_deleted("Acme"),
    lambda s: s.client_renamed("Acme", "Zorg")])      # merged into it
def test_a_numbered_project_of_an_earlier_client_is_not_taken_over(
        tmp_path, hub, leaves):
    svc = HubPushService(tmp_path)
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    svc.client_renamed("Acme", "Zorg")
    svc.push_session(_meeting("S2", "Acme"))
    leaves(svc)
    svc.push_session(_meeting("S3", "Acme"))
    assert _sent_to(hub) == ["P-41", "P-42", "P-43"]
    assert _data(svc)[CONNECTION_KEY]["clientProjects"]["acme"][
        "projectName"] == "Acme (3)"


def test_the_first_project_of_an_empty_workspace_is_created(
        svc, hub, monkeypatch):
    hub.projects.clear()
    monkeypatch.setattr(hub, "_context", lambda query: "Welcome")
    svc.connect(hub_url=HUB, token=TOKEN)
    svc.push_session(_meeting("S1", "Acme"))
    assert _sent_to(hub) == ["P-41"]


@pytest.mark.parametrize("other", ["ACME Corp", "  acme   corp "])
def test_names_that_differ_in_case_or_spaces_are_one_client(tmp_path, hub, other):
    svc = HubPushService(tmp_path)
    svc.connect(hub_url=HUB, token=TOKEN)
    assert _push_as(svc, "Acme Corp", "S1") == _push_as(svc, other, "S2")
    assert hub.names().count("upsert_project") == 1


def test_two_meetings_of_a_new_client_at_once_make_one_project(tmp_path, hub):
    svc = HubPushService(tmp_path)
    svc.connect(hub_url=HUB, token=TOKEN)
    threads = [threading.Thread(target=svc.push_session, args=(_meeting(s, "Acme"),))
               for s in ("S1", "S2", "S3")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert hub.names().count("upsert_project") == 1
    assert _sent_to(hub) == ["P-41"] * 3
