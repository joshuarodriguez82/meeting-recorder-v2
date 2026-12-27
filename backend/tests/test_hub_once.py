"""Each thing reaches the Context Hub once, also when a push is cut off.

Decisions are part of the meeting record only. A task whose answer was lost
is looked up before it is sent again. A record that is older than the 100
the hub lists is corrected by its own id.

The answers of list_tasks, get_task and get_session are in the form the hub
gave on 2026-12-26 and 27, content replaced: a task's row has no tags, a task
comes as JSON, and a record that is not there is not named. list_tasks takes
no tag (it ignores one), and ends a list that goes on with a cursor.
"""
import json
import threading
import urllib.error

import pytest

from _app_import import _stub_optional_modules

_stub_optional_modules()

from models.extraction import ActionItem, Decision  # noqa: E402
from services import hub_push_service as hps  # noqa: E402
from services.export_worker import HubPushWorker  # noqa: E402
from services.hub_push_service import HubPushService, HubTransient  # noqa: E402
from test_hub_push import _patch_http, _rpc_ok, _rpc_tool_error, _sample_session  # noqa: E402
from test_hub_push_ledger import svc  # noqa: E402,F401


class Hub:
    """Keeps records and tasks as the hub does. ``lose`` names a tool whose
    next call is saved and its answer lost."""

    def __init__(self):
        self.records, self.tasks, self.used = [], [], []
        self.lose = ""
        self.fail = {}      # tool -> what its next call does instead

    def __call__(self, req, payload):
        params = payload.get("params") or {}
        name, args = params.get("name"), params.get("arguments") or {}
        if name == "use_tool":
            name, args = args.get("name"), args.get("arguments") or {}
        self.used.append((name, args))
        failure = self.fail.pop(name, None)
        if failure is not None:
            if isinstance(failure, BaseException):
                raise failure
            return failure
        answer = getattr(self, "_" + name)(args)
        if self.lose == name:
            self.lose = ""
            raise TimeoutError("timed out")
        return answer

    def named(self, name):
        return [a for n, a in self.used if n == name]

    def _record_session(self, args):
        rid = f"S-{len(self.records) + 1}"
        self.records.append({
            "id": rid, "version": 1, "kind": "meeting", "links": args["links"],
            "startedAt": args.get("started_at"), **self._said(args)})
        return _rpc_ok(f"Recorded session **{rid}** for project "
                       f"**{args['project_id']}**.")

    @staticmethod
    def _said(args):
        return {"goal": args["goal"], "done": args["done"],
                "nextSteps": args["next_steps"],
                "decisions": args.get("decisions", []),
                "openQuestions": args.get("open_questions", [])}

    def _list_sessions(self, args):
        rows = [r for r in reversed(self.records)
                if (r["startedAt"] or "") >= args.get("since", "")]
        return _rpc_ok(json.dumps({"items": rows[:args["limit"]]}))

    def _get_session(self, args):
        for r in self.records:
            if r["id"] == args["session_id"]:
                return _rpc_ok(
                    f"# {r['id']}: {r['goal']}\n"
                    "Project: P-10 | Kind: meeting | Tool: other | Author: A "
                    f"Doe | Date: 2026-12-26 | Version: {r['version']}\n\n"
                    "## Done\n- x")
        return _rpc_tool_error("Not found: No such session.")

    def _update_session(self, args):
        record = next(r for r in self.records if r["id"] == args["session_id"])
        if args["version"] != record["version"]:
            return _rpc_tool_error("The record has changed since")
        record.update(self._said(args), version=record["version"] + 1)
        return _rpc_ok("Saved OK")

    def _save_memory(self, args):
        return _rpc_ok("Saved OK")

    def _create_task(self, args):
        tid = f"T-{len(self.tasks) + 1}"
        self.tasks.append({**args, "id": tid})
        return _rpc_ok(f"Created **{tid}**")

    def _list_tasks(self, args):
        rows = [f"- [{t['status']}] **{t['id']}** {t['title']} (medium) "
                f"({t['project_id']})"
                + (f" due {t['due_date']}" if t.get("due_date") else "")
                for t in reversed(self.tasks)
                if t["status"] in args["status"]
                and t["project_id"] == args["project_id"]]
        start = 0
        if "cursor" in args:
            if not args["cursor"].startswith("eyJ-_"):
                return _rpc_tool_error(
                    "Invalid input: The cursor is not valid for this list.")
            start = int(args["cursor"].removeprefix("eyJ-_"))
        end = start + args["limit"]
        page = rows[start:end]
        if len(rows) > end:
            page.append(f"More results: pass cursor eyJ-_{end}.")
        return _rpc_ok("\n".join(page) or "No matching tasks.")

    def _get_task(self, args):
        t = next(t for t in self.tasks if t["id"] == args["task_id"])
        return _rpc_ok(json.dumps({
            "wsId": "ws", "id": t["id"], "projectId": t["project_id"],
            "title": t["title"], "description": t.get("description", ""),
            "status": t["status"], "priority": "medium", "tags": t["tags"]}))


@pytest.fixture
def hub(monkeypatch):
    fake = Hub()
    _patch_http(monkeypatch, fake)
    return fake


def _titles(hub):
    return [t["title"] for t in hub.tasks]


def _lost(svc, session):  # noqa: F811
    with pytest.raises(HubTransient):
        svc.push_session(session)


# ── Decisions ───────────────────────────────────────────────────────


def test_decisions_go_into_the_record_and_nowhere_else(svc, hub):  # noqa: F811
    result = svc.push_session(_sample_session())
    assert [n for n, _ in hub.used] == ["record_session", "create_task"]
    assert hub.records[0]["decisions"] == [
        "Use blue/green routing: Route 10% pilot traffic first "
        "(why: Reduces cutover risk)"]
    assert "memories_created" not in result


def test_a_long_reason_is_shortened_and_the_decision_is_whole(svc, hub):  # noqa: F811
    session = _sample_session()
    decided = "Keep the old carrier for the toll-free numbers " * 8
    session.decisions_struct = [
        Decision(title="Carrier", decided=decided.strip(),
                 rationale="it is cheaper for everyone " * 30),
        Decision(title="x" * 495, rationale="it is cheaper")]
    svc.push_session(session)
    first, second = hub.records[0]["decisions"]
    assert len(first) <= 500
    assert first.startswith(f"Carrier: {decided.strip()} (why: it is cheaper")
    assert first.endswith("…)")
    assert second == "x" * 495, "no room for a reason that would say anything"


def test_a_meeting_sent_with_memories_is_only_corrected(svc, hub):  # noqa: F811
    """As 2.92.2 left it: record without the reason, a task, a memory."""
    session = _sample_session()
    decision = session.decisions_struct[0]
    reason, decision.rationale = decision.rationale, ""
    svc.push_session(session)
    path = svc._dir / "session_SESS0001.hub.json"
    note = json.loads(path.read_text())
    note["ws-personal/P-10"]["memories"] = ["0123456789abcdef"]
    path.write_text(json.dumps(note))
    decision.rationale = reason
    hub.used.clear()

    result = svc.push_session(session)

    assert [n for n, _ in hub.used] == ["list_sessions", "update_session"]
    assert result["session_pushed"] and result["tasks_created"] == 0
    assert hub.records[0]["decisions"][0].endswith("(why: Reduces cutover risk)")
    assert len(hub.records) == len(hub.tasks) == 1
    assert json.loads(path.read_text())["ws-personal/P-10"]["memories"] == [
        "0123456789abcdef"]
    assert svc.push_session(session)["skipped"] is True


# ── A task whose answer was lost ────────────────────────────────────


def test_a_task_that_arrived_is_not_made_again(svc, hub):  # noqa: F811
    session = _sample_session()
    hub.lose = "create_task"
    _lost(svc, session)
    hub.used.clear()

    result = svc.push_session(session)

    assert _titles(hub) == ["Send cutover checklist"]
    assert [n for n, _ in hub.used] == ["list_tasks", "get_task"]
    assert hub.named("list_tasks")[0] == {
        "workspace_id": "ws-personal", "project_id": "P-10",
        "status": ["backlog", "up_next", "in_progress", "blocked", "done"],
        "limit": 100}
    assert result["tasks_created"] == 0
    hub.used.clear()
    assert svc.push_session(session)["skipped"] is True
    assert hub.used == []


def test_a_task_that_did_not_arrive_is_sent_again(svc, hub):  # noqa: F811
    hub.fail["create_task"] = TimeoutError("timed out")
    session = _sample_session()
    _lost(svc, session)
    assert svc.push_session(session)["tasks_created"] == 1
    assert _titles(hub) == ["Send cutover checklist"]


@pytest.mark.parametrize("moved_to", ["up_next", "in_progress", "blocked", "done"])
def test_a_task_somebody_has_taken_up_is_still_found(svc, hub, moved_to):  # noqa: F811
    session = _sample_session()
    hub.lose = "create_task"
    _lost(svc, session)
    hub.tasks[0]["status"] = moved_to
    svc.push_session(session)
    assert len(hub.tasks) == 1


def test_the_same_action_of_another_meeting_is_not_taken_for_it(svc, hub):  # noqa: F811
    svc.push_session(_sample_session("SESS0002"))
    session = _sample_session()
    hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    svc.push_session(session)
    assert len(hub.tasks) == 2
    assert "Meeting: [[S-2]]" in hub.tasks[1]["description"]


def test_a_longer_title_is_not_taken_for_it(svc, hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text="Book the room (again)"), ActionItem(text="Book the room")]
    calls = []
    real = hub._create_task

    def second_lost(args):
        calls.append(args)
        if len(calls) == 2:
            raise TimeoutError("timed out")
        return real(args)
    hub._create_task = second_lost
    _lost(svc, session)
    svc.push_session(session)
    assert _titles(hub) == ["Book the room (again)", "Book the room"]


def test_long_actions_that_begin_alike_are_told_apart(svc, hub):  # noqa: F811
    start = "Send the slides on the cutover timing and the open dependencies to "
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text=start + "the network team before Friday"),
        ActionItem(text=start + "the network team before Monday")]
    calls = []
    real = hub._create_task

    def second_lost(args):
        calls.append(args)
        if len(calls) == 2:
            raise TimeoutError("timed out")
        return real(args)
    hub._create_task = second_lost
    _lost(svc, session)
    svc.push_session(session)
    assert len(hub.tasks) == 2 and hub.tasks[0]["title"] == hub.tasks[1]["title"]


def test_a_long_action_with_quotes_is_found(svc, hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [ActionItem(
        text='Rename the queue "General" to "Billing – first line" in the '
             "routing sheet and tell the team leads before the cutover")]
    hub.lose = "create_task"
    _lost(svc, session)
    svc.push_session(session)
    assert len(hub.tasks) == 1


def test_a_task_with_a_due_date_is_found(svc, hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text="Book the room", due="2026-12-30")]
    hub.lose = "create_task"
    _lost(svc, session)
    svc.push_session(session)
    assert len(hub.tasks) == 1


def test_a_row_with_tags_is_understood_too(svc, hub, monkeypatch):  # noqa: F811
    """The hub's long rows have them."""
    session = _sample_session()
    hub.lose = "create_task"
    _lost(svc, session)
    title = hub.tasks[0]["title"]
    hub.fail["list_tasks"] = _rpc_ok(
        f"- [backlog] **T-1** {title} (medium) (P-10) [meeting-action]")
    svc.push_session(session)
    assert len(hub.tasks) == 1


def test_a_speaker_named_between_the_tries_makes_no_second_task(svc, hub):  # noqa: F811
    from models.speaker import Speaker
    session = _sample_session()
    session.speakers = {"SPEAKER_03": Speaker("SPEAKER_03", "")}
    session.action_items_struct = [ActionItem(text="Send SPEAKER_03 the plan")]
    hub.lose = "create_task"
    _lost(svc, session)
    session.speakers["SPEAKER_03"].display_name = "Jane Doe"
    svc.push_session(session)
    assert _titles(hub) == ["Send SPEAKER_03 the plan"]


@pytest.mark.parametrize("answer", [
    _rpc_tool_error("Invalid input"), _rpc_ok("Something else"), _rpc_ok("")])
def test_while_it_cannot_be_found_out_no_task_is_made(svc, hub, answer):  # noqa: F811
    session = _sample_session()
    hub.lose = "create_task"
    _lost(svc, session)
    hub.fail["list_tasks"] = answer
    result = svc.push_session(session)
    assert len(hub.tasks) == 1 and result["tasks_created"] == 0
    status = svc.bindings()[hps.scope_key("acme", "contact center")]
    assert "could not be looked up" in status["last_push_result"]
    svc.push_session(session)       # now it can
    assert len(hub.tasks) == 1
    hub.used.clear()
    assert svc.push_session(session)["skipped"] is True


def _others(hub, count):
    hub.tasks += [{
        "id": f"T-{n}", "title": f"Other {n}", "status": "backlog",
        "project_id": "P-10", "tags": ["mine"]}
        for n in range(1000, 1000 + count)]


@pytest.mark.parametrize("others", [99, 100, 101, 250])
@pytest.mark.parametrize("arrived", [True, False])
def test_in_a_large_project_the_task_is_there_once(svc, hub, others, arrived):  # noqa: F811
    """Its last page has to be read: not found on the first, the task was
    never made (a project had 101 on 2026-12-27)."""
    session = _sample_session()
    if arrived:
        hub.lose = "create_task"
    else:
        hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    _others(hub, others)
    svc.push_session(session)
    assert _titles(hub).count("Send cutover checklist") == 1
    hub.used.clear()
    assert svc.push_session(session)["skipped"] is True


@pytest.mark.parametrize("second", [
    _rpc_tool_error("Invalid input: The cursor is not valid for this list."),
    _rpc_ok("Something else")])
def test_a_list_that_breaks_off_makes_no_task(svc, hub, second):  # noqa: F811
    session = _sample_session()
    hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    _others(hub, 150)
    real = hub._list_tasks
    hub._list_tasks = lambda args: second if "cursor" in args else real(args)
    assert svc.push_session(session)["tasks_created"] == 0
    hub._list_tasks = real
    assert svc.push_session(session)["tasks_created"] == 1


def test_a_list_that_never_ends_is_left(svc, hub):  # noqa: F811
    session = _sample_session()
    hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    hub.used.clear()
    hub._list_tasks = lambda args: _rpc_ok(
        "- [backlog] **T-9** Other (medium) (P-10)\n"
        "More results: pass cursor eyJ-_1.")
    assert svc.push_session(session)["tasks_created"] == 0
    assert len(hub.named("list_tasks")) == 2


def test_a_refused_task_is_not_looked_up(svc, hub):  # noqa: F811
    hub.fail["create_task"] = _rpc_tool_error("title is not allowed")
    session = _sample_session()
    svc.push_session(session)
    hub.used.clear()
    svc.push_session(session)
    assert [n for n, _ in hub.used] == ["create_task"]


@pytest.mark.parametrize("never_left", [
    urllib.error.URLError(ConnectionRefusedError()),
    urllib.error.HTTPError("u", 429, "Too many", {}, None)])
def test_what_never_reached_the_hub_is_not_looked_for(svc, hub, never_left):  # noqa: F811
    session = _sample_session()
    hub.fail["record_session"] = never_left
    _lost(svc, session)
    hub.fail["create_task"] = never_left
    _lost(svc, session)
    hub.used.clear()
    svc.push_session(session)
    assert [n for n, _ in hub.used] == ["create_task"]


def test_closing_the_app_in_a_send_makes_nothing_twice(svc, hub, tmp_path):  # noqa: F811
    session = _sample_session()
    session.action_items_struct.append(ActionItem(text="Book the room"))
    real = hub._create_task

    def closed(args):
        real(args)
        raise KeyboardInterrupt
    hub._create_task = closed
    with pytest.raises(KeyboardInterrupt):
        svc.push_session(session)
    hub._create_task = real

    HubPushService(tmp_path).push_session(session)

    assert len(hub.records) == 1
    assert _titles(hub) == ["Send cutover checklist", "Book the room"]


# ── More meetings than the hub lists ────────────────────────────────


def _newer(hub, count=100):
    hub.records += [{
        "id": f"S-{n}", "version": 1, "links": [], "goal": "g",
        "startedAt": "2027-01-01T00:00:00Z"}
        for n in range(500, 500 + count)]


def test_a_record_older_than_the_list_is_corrected_by_its_id(svc, hub):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    _newer(hub)
    for n, text in enumerate(("Changed once", "Changed twice"), 1):
        session.summary = f"- {text}"
        hub.used.clear()
        assert svc.push_session(session)["session_pushed"] is True
        assert hub.records[0]["done"] == [text]
        assert hub.records[0]["version"] == n + 1
    assert hub.named("record_session") == []


def test_an_old_record_edited_on_the_hub_is_left_alone(svc, hub):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    _newer(hub)
    hub.records[0].update(done=["Edited by hand"], version=2)
    session.summary = "- Changed"
    svc.push_session(session)
    assert hub.named("update_session") == []
    assert hub.records[0]["done"] == ["Edited by hand"]


def test_a_lost_correction_of_an_old_record_is_not_guessed_at(svc, hub):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    _newer(hub)
    session.summary = "- Changed once"
    hub.lose = "update_session"
    _lost(svc, session)
    session.summary = "- Changed twice"
    hub.used.clear()
    assert svc.push_session(session)["session_pushed"] is False
    assert hub.named("update_session") == []


def test_an_old_record_deleted_on_the_hub_stays_deleted(svc, hub):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    _newer(hub)
    del hub.records[0]
    session.summary = "- Changed"
    svc.push_session(session)
    hub.used.clear()
    assert svc.push_session(session)["skipped"] is True
    assert len(hub.records) == 100


@pytest.mark.parametrize("answer", [
    "Something else", "# S-1: g\nProject: P-10 | Kind: meeting",
    "# S-2: g\nProject: P-10 | Kind: meeting | Version: 1"])
def test_an_answer_about_a_record_that_is_not_understood(svc, hub, answer):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    _newer(hub)
    session.summary = "- Changed"
    hub.fail["get_session"] = _rpc_ok(answer)
    assert svc.push_session(session)["session_pushed"] is False
    assert hub.named("update_session") == []


def test_a_first_record_that_may_be_past_the_list_is_not_made_again(svc, hub):  # noqa: F811
    hub.lose = "record_session"
    session = _sample_session()
    _lost(svc, session)
    _newer(hub)
    svc.push_session(session)
    assert len(hub.records) == 101
    assert len(hub.named("record_session")) == 1


def test_a_first_record_that_never_arrived_is_sent_to_a_large_project(svc, hub):  # noqa: F811
    _newer(hub)
    for record in hub.records:
        record["startedAt"] = "2026-01-01T00:00:00Z"
    hub.fail["record_session"] = TimeoutError("timed out")
    session = _sample_session()
    _lost(svc, session)
    hub.used.clear()
    assert svc.push_session(session)["session_pushed"] is True
    assert len(hub.records) == 101
    assert hub.named("list_sessions")[-1]["since"].startswith("2026-12-15")


# ── Pressed twice ───────────────────────────────────────────────────


def test_a_meeting_queued_again_while_it_waits_runs_once(svc, hub):  # noqa: F811
    busy, go, ran = threading.Event(), threading.Event(), []

    def push(sid):
        busy.set()
        assert go.wait(2)
        ran.append(sid)
    worker = HubPushWorker(push)
    worker.enqueue("A")
    assert busy.wait(2)
    for _ in range(2):          # Send past meetings, twice
        worker.enqueue("B")
    go.set()
    worker._q.join()
    assert ran == ["A", "B"]


def test_two_pushes_of_one_meeting_at_once_send_it_once(svc, hub):  # noqa: F811
    session = _sample_session()
    threads = [threading.Thread(target=svc.push_session, args=(session,))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(hub.records) == len(hub.tasks) == 1
