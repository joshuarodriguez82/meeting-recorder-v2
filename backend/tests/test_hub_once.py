"""Each thing reaches the Context Hub once, also when a push is cut off.

Decisions are part of the meeting record only. A task whose answer was lost
is looked up before it is sent again. A record is found however many came
after it.

The answers of list_tasks, get_task and list_sessions are in the form the hub
gave on 2026-12-26 and 27, content replaced: a task's row has no tags, and a
task comes as JSON. list_tasks takes no tag (it ignores one). Both lists give
100 at a time and a cursor when they go on.

The answers about an external_id are as the hub gave them on 2027-01-01. It
takes one since 2026-12-30; a hub from before refuses the field.
"""
import datetime
import json
import threading
import urllib.error

import pytest

from _app_import import _stub_optional_modules

_stub_optional_modules()

from models.extraction import ActionItem, Decision, OpenQuestion  # noqa: E402
from services import hub_push_service as hps  # noqa: E402
from services.export_worker import HubPushWorker  # noqa: E402
from services.hub_push_service import HubPushService, HubTransient  # noqa: E402
from test_hub_push import _patch_http, _rpc_ok, _rpc_tool_error, _sample_session, day_of_the_sample  # noqa: E402,F401
from test_hub_push_ledger import svc  # noqa: E402,F401


class Hub:
    """Keeps records and tasks as the hub does. ``lose`` names a tool whose
    next call is saved and its answer lost. ``ids``: whether it knows
    external_id."""

    def __init__(self, ids=True):
        self.ids = ids
        self.records, self.tasks, self.used = [], [], []
        self.lose = ""
        self.fail = {}      # tool -> what its next call does instead

    def __call__(self, req, payload):
        params = payload.get("params") or {}
        name, args = params.get("name"), params.get("arguments") or {}
        if name == "use_tool":
            name, args = args.get("name"), args.get("arguments") or {}
        if refused := self._unknown(args, name):
            return refused          # and is not counted as used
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

    @staticmethod
    def _too_large(args):
        """The hub counts the bytes of all it stores but the attendees, and
        for a correction only of what the record says."""
        counted = {"decisions": [], "files": [], "commits": [],
                   "open_questions": [], "artifacts": [], **{
                       k: v for k, v in args.items()
                       if k not in ("attendees", "workspace_id", "version",
                                    "session_id")}}
        size = len(json.dumps(counted, ensure_ascii=False,
                              separators=(",", ":")).encode())
        return _rpc_tool_error(
            f"Payload too large: The summary is {size} bytes. "
            "The limit is 8192.") if size > 8192 else None

    def _unknown(self, args, tool):
        return None if self.ids or "external_id" not in args else (
            _rpc_tool_error(f"Invalid input for {tool}: "
                            'Unrecognized key: "external_id"'))

    @staticmethod
    def _holder(items, args):
        """The item of this project that was sent with the same id."""
        return next((i for i in items if "external_id" in args
                     and i.get("externalId") == args["external_id"]
                     and i.get("projectId") == args["project_id"]), None)

    def _record_session(self, args):
        counted = {k: v for k, v in args.items() if k != "external_id"}
        if refused := self._too_large(counted):
            return refused
        if there := self._holder(self.records, args):
            return _rpc_ok(
                f"Session **{there['id']}** of project "
                f"**{args['project_id']}** in workspace `ws` was already "
                "there.\n\nWarnings:\n- Nothing was written: this record was "
                "already there, with the same external_id. Memories and "
                "close_tasks of this call were not read.")
        rid = f"S-{len(self.records) + 1}"
        self.records.append({
            "id": rid, "version": 1, "kind": "meeting", "links": args["links"],
            "projectId": args["project_id"],
            **({"externalId": args["external_id"]}
               if "external_id" in args else {}),
            "startedAt": args.get("started_at"),
            "attendees": args.get("attendees", []), **self._said(args)})
        return _rpc_ok(f"Recorded session **{rid}** for project "
                       f"**{args['project_id']}**.")

    @staticmethod
    def _said(args):
        return {"goal": args["goal"], "done": args["done"],
                "nextSteps": args["next_steps"],
                "decisions": args.get("decisions", []),
                "openQuestions": args.get("open_questions", [])}

    def _list_sessions(self, args):
        if "external_id" in args:
            there = self._holder(self.records, args)
            return _rpc_ok(json.dumps({"items": [there] if there else []}))
        rows, refused, more = self._page(list(reversed(self.records)), args)
        return refused or _rpc_ok(json.dumps(
            {"items": rows, **({"nextCursor": more} if more else {})}))

    @staticmethod
    def _page(rows, args):
        """The part of a list that is asked for, or the hub's refusal, and
        the cursor for what follows."""
        start = 0
        if "cursor" in args:
            if not args["cursor"].startswith("eyJ-_"):
                return [], _rpc_tool_error(
                    "Invalid input: The cursor is not valid for this list."), ""
            start = int(args["cursor"].removeprefix("eyJ-_"))
        end = start + args["limit"]
        return rows[start:end], None, f"eyJ-_{end}" if len(rows) > end else ""

    def _update_session(self, args):
        record = next(r for r in self.records if r["id"] == args["session_id"])
        if args["version"] != record["version"]:
            return _rpc_tool_error("The record has changed since")
        if refused := self._too_large(args):
            return refused
        record.update(self._said(args), version=record["version"] + 1,
                      **{k: args[k] for k in ("links", "attendees") if k in args})
        return _rpc_ok("Saved OK")

    def _save_memory(self, args):
        return _rpc_ok("Saved OK")

    def _create_task(self, args):
        if there := self._holder(self.tasks, args):
            return _rpc_ok(
                f"Nothing was written: task **{there['id']}** was already "
                "there with this external_id (status: backlog, version: 1).")
        tid = f"T-{len(self.tasks) + 1}"
        self.tasks.append({**args, "id": tid, "projectId": args["project_id"],
                           "externalId": args.get("external_id")})
        return _rpc_ok(f"Created **{tid}**")

    def _list_tasks(self, args):
        rows = [f"- [{t['status']}] **{t['id']}** {t['title']} (medium) "
                f"({t['project_id']})"
                + (f" due {t['due_date']}" if t.get("due_date") else "")
                for t in reversed(self.tasks)
                if t["status"] in args["status"]
                and t["project_id"] == args["project_id"]]
        page, refused, more = self._page(rows, args)
        if more:
            page.append(f"More results: pass cursor {more}.")
        return refused or _rpc_ok("\n".join(page) or "No matching tasks.")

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


@pytest.fixture
def older_hub(monkeypatch):
    """A hub that knows no external_id, so a lost answer is looked up."""
    fake = Hub(ids=False)
    _patch_http(monkeypatch, fake)
    return fake


@pytest.fixture(params=["sent on its day", "sent later"])
def either_day(request, monkeypatch):
    """A past meeting is looked for on the hub before it goes."""
    if request.param == "sent later":
        monkeypatch.setattr(
            hps, "_now", lambda: datetime.datetime(2027, 1, 16, 18, 0))


@pytest.fixture(params=["knows ids", "older"])
def either_hub(request, monkeypatch, either_day):
    fake = Hub(ids=request.param == "knows ids")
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


def test_a_task_that_arrived_is_not_made_again(svc, older_hub):  # noqa: F811
    session = _sample_session()
    older_hub.lose = "create_task"
    _lost(svc, session)
    older_hub.used.clear()

    result = svc.push_session(session)

    assert _titles(older_hub) == ["Send cutover checklist"]
    assert [n for n, _ in older_hub.used] == ["list_tasks", "get_task"]
    assert older_hub.named("list_tasks")[0] == {
        "workspace_id": "ws-personal", "project_id": "P-10",
        "status": ["backlog", "up_next", "in_progress", "blocked", "done"],
        "limit": 100}
    assert result["tasks_created"] == 0
    older_hub.used.clear()
    assert svc.push_session(session)["skipped"] is True
    assert older_hub.used == []


def test_a_task_that_did_not_arrive_is_sent_again(svc, either_hub):  # noqa: F811
    either_hub.fail["create_task"] = TimeoutError("timed out")
    session = _sample_session()
    _lost(svc, session)
    assert svc.push_session(session)["tasks_created"] == 1
    assert _titles(either_hub) == ["Send cutover checklist"]


@pytest.mark.parametrize("moved_to", ["up_next", "in_progress", "blocked", "done"])
def test_a_task_somebody_has_taken_up_is_still_found(svc, either_hub, moved_to):  # noqa: F811
    session = _sample_session()
    either_hub.lose = "create_task"
    _lost(svc, session)
    either_hub.tasks[0]["status"] = moved_to
    svc.push_session(session)
    assert len(either_hub.tasks) == 1


def test_the_same_action_of_another_meeting_is_not_taken_for_it(svc, either_hub):  # noqa: F811
    svc.push_session(_sample_session("SESS0002"))
    session = _sample_session()
    either_hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    svc.push_session(session)
    assert len(either_hub.tasks) == 2
    assert "Meeting: [[S-2]]" in either_hub.tasks[1]["description"]


def test_a_longer_title_is_not_taken_for_it(svc, either_hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text="Book the room (again)"), ActionItem(text="Book the room")]
    calls = []
    real = either_hub._create_task

    def second_lost(args):
        calls.append(args)
        if len(calls) == 2:
            raise TimeoutError("timed out")
        return real(args)
    either_hub._create_task = second_lost
    _lost(svc, session)
    svc.push_session(session)
    assert _titles(either_hub) == ["Book the room (again)", "Book the room"]


def test_long_actions_that_begin_alike_are_told_apart(svc, either_hub):  # noqa: F811
    start = "Send the slides on the cutover timing and the open dependencies to "
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text=start + "the network team before Friday"),
        ActionItem(text=start + "the network team before Monday")]
    calls = []
    real = either_hub._create_task

    def second_lost(args):
        calls.append(args)
        if len(calls) == 2:
            raise TimeoutError("timed out")
        return real(args)
    either_hub._create_task = second_lost
    _lost(svc, session)
    svc.push_session(session)
    assert len(either_hub.tasks) == 2 and either_hub.tasks[0]["title"] == either_hub.tasks[1]["title"]


def test_a_long_action_with_quotes_is_found(svc, either_hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [ActionItem(
        text='Rename the queue "General" to "Billing – first line" in the '
             "routing sheet and tell the team leads before the cutover")]
    either_hub.lose = "create_task"
    _lost(svc, session)
    svc.push_session(session)
    assert len(either_hub.tasks) == 1


def test_a_task_with_a_due_date_is_found(svc, either_hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text="Book the room", due="2026-12-30")]
    either_hub.lose = "create_task"
    _lost(svc, session)
    svc.push_session(session)
    assert len(either_hub.tasks) == 1


def test_a_row_with_tags_is_understood_too(svc, older_hub, monkeypatch):  # noqa: F811
    """The older_hub's long rows have them."""
    session = _sample_session()
    older_hub.lose = "create_task"
    _lost(svc, session)
    title = older_hub.tasks[0]["title"]
    older_hub.fail["list_tasks"] = _rpc_ok(
        f"- [backlog] **T-1** {title} (medium) (P-10) [meeting-action]")
    svc.push_session(session)
    assert len(older_hub.tasks) == 1


def test_a_speaker_named_between_the_tries_makes_no_second_task(svc, either_hub):  # noqa: F811
    from models.speaker import Speaker
    session = _sample_session()
    session.speakers = {"SPEAKER_03": Speaker("SPEAKER_03", "")}
    session.action_items_struct = [ActionItem(text="Send SPEAKER_03 the plan")]
    either_hub.lose = "create_task"
    _lost(svc, session)
    session.speakers["SPEAKER_03"].display_name = "Jane Doe"
    svc.push_session(session)
    assert _titles(either_hub) == ["Send SPEAKER_03 the plan"]


@pytest.mark.parametrize("answer", [
    _rpc_tool_error("Invalid input"), _rpc_ok("Something else"), _rpc_ok("")])
def test_while_it_cannot_be_found_out_no_task_is_made(svc, older_hub, answer):  # noqa: F811
    session = _sample_session()
    older_hub.lose = "create_task"
    _lost(svc, session)
    older_hub.fail["list_tasks"] = answer
    result = svc.push_session(session)
    assert len(older_hub.tasks) == 1 and result["tasks_created"] == 0
    status = svc.bindings()[hps.scope_key("acme", "contact center")]
    assert "could not be looked up" in status["last_push_result"]
    svc.push_session(session)       # now it can
    assert len(older_hub.tasks) == 1
    older_hub.used.clear()
    assert svc.push_session(session)["skipped"] is True


def _others(hub, count):
    hub.tasks += [{
        "id": f"T-{n}", "title": f"Other {n}", "status": "backlog",
        "project_id": "P-10", "tags": ["mine"]}
        for n in range(1000, 1000 + count)]


@pytest.mark.parametrize("others", [99, 100, 101, 250])
@pytest.mark.parametrize("arrived", [True, False])
def test_in_a_large_project_the_task_is_there_once(svc, either_hub, others, arrived):  # noqa: F811
    """Its last page has to be read: not found on the first, the task was
    never made (a project had 101 on 2026-12-27)."""
    session = _sample_session()
    if arrived:
        either_hub.lose = "create_task"
    else:
        either_hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    _others(either_hub, others)
    svc.push_session(session)
    assert _titles(either_hub).count("Send cutover checklist") == 1
    either_hub.used.clear()
    assert svc.push_session(session)["skipped"] is True


@pytest.mark.parametrize("second", [
    _rpc_tool_error("Invalid input: The cursor is not valid for this list."),
    _rpc_ok("Something else")])
def test_a_list_that_breaks_off_makes_no_task(svc, older_hub, second):  # noqa: F811
    session = _sample_session()
    older_hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    _others(older_hub, 150)
    real = older_hub._list_tasks
    older_hub._list_tasks = lambda args: second if "cursor" in args else real(args)
    assert svc.push_session(session)["tasks_created"] == 0
    older_hub._list_tasks = real
    assert svc.push_session(session)["tasks_created"] == 1


def test_a_list_that_never_ends_is_left(svc, older_hub):  # noqa: F811
    session = _sample_session()
    older_hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    older_hub.used.clear()
    older_hub._list_tasks = lambda args: _rpc_ok(
        "- [backlog] **T-9** Other (medium) (P-10)\n"
        "More results: pass cursor eyJ-_1.")
    assert svc.push_session(session)["tasks_created"] == 0
    assert len(older_hub.named("list_tasks")) == 2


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


def test_closing_the_app_in_a_send_makes_nothing_twice(svc, either_hub, tmp_path):  # noqa: F811
    session = _sample_session()
    session.action_items_struct.append(ActionItem(text="Book the room"))
    real = either_hub._create_task

    def closed(args):
        real(args)
        raise KeyboardInterrupt
    either_hub._create_task = closed
    with pytest.raises(KeyboardInterrupt):
        svc.push_session(session)
    either_hub._create_task = real

    HubPushService(tmp_path).push_session(session)

    assert len(either_hub.records) == 1
    assert _titles(either_hub) == ["Send cutover checklist", "Book the room"]


# ── More meetings than the hub lists at once ────────────────────────


def _newer(hub, count=100):
    hub.records += [{
        "id": f"S-{n}", "version": 1, "links": [], "goal": "g",
        "startedAt": "2027-01-01T00:00:00Z"}
        for n in range(500, 500 + count)]


@pytest.mark.parametrize("newer", [99, 100, 250])
def test_a_record_past_the_first_list_is_corrected(svc, either_hub, newer):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    _newer(either_hub, newer)
    for n, text in enumerate(("Changed once", "Changed twice"), 1):
        session.summary = f"- {text}"
        assert svc.push_session(session)["session_pushed"] is True
        assert either_hub.records[0]["done"] == [text]
        assert either_hub.records[0]["version"] == n + 1
    assert len(either_hub.named("record_session")) == 1


def test_an_old_record_edited_on_the_hub_is_left_alone(svc, hub):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    _newer(hub)
    hub.records[0].update(done=["Edited by hand"], version=2)
    session.summary = "- Changed"
    svc.push_session(session)
    assert hub.named("update_session") == []
    assert hub.records[0]["done"] == ["Edited by hand"]


def test_a_lost_correction_of_an_old_record_is_known_as_ours(svc, either_hub):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    _newer(either_hub)
    session.summary = "- Changed once"
    either_hub.lose = "update_session"
    _lost(svc, session)
    session.summary = "- Changed twice"
    assert svc.push_session(session)["session_pushed"] is True
    assert either_hub.records[0]["done"] == ["Changed twice"]
    assert either_hub.records[0]["version"] == 3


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


@pytest.mark.parametrize("started", [True, False])
@pytest.mark.parametrize("newer", [99, 100, 250])
@pytest.mark.parametrize("arrived", [True, False])
def test_a_first_record_with_no_answer_is_there_once(  # noqa: F811
        svc, either_hub, arrived, newer, started):
    """With 100 later ones, one that had not arrived was never recorded."""
    session = _sample_session()
    if not started:
        session.started_at = None
    if arrived:
        either_hub.lose = "record_session"
    else:
        either_hub.fail["record_session"] = TimeoutError("timed out")
    _lost(svc, session)
    _newer(either_hub, newer)
    for _ in range(2):
        svc.push_session(session)
    assert len([r for r in either_hub.records if r["links"]]) == 1
    assert len(either_hub.records) == newer + 1
    either_hub.used.clear()
    assert svc.push_session(session)["skipped"] is True


@pytest.mark.parametrize("second", [
    _rpc_tool_error("Invalid input: The cursor is not valid for this list."),
    _rpc_ok("Something else")])
def test_records_that_break_off_are_tried_again(svc, older_hub, second):  # noqa: F811
    session = _sample_session()
    older_hub.fail["record_session"] = TimeoutError("timed out")
    _lost(svc, session)
    _newer(older_hub, 150)
    real = older_hub._list_sessions
    older_hub._list_sessions = lambda args: second if "cursor" in args else real(args)
    assert svc.push_session(session)["session_pushed"] is False
    assert len(older_hub.records) == 150
    older_hub._list_sessions = real
    assert svc.push_session(session)["session_pushed"] is True
    assert len(older_hub.records) == 151


def test_records_that_never_end_are_left(svc, older_hub):  # noqa: F811
    session = _sample_session()
    older_hub.fail["record_session"] = TimeoutError("timed out")
    _lost(svc, session)
    older_hub.used.clear()
    older_hub._list_sessions = lambda args: _rpc_ok(json.dumps(
        {"items": [], "nextCursor": "eyJ-_0"}))
    assert svc.push_session(session)["session_pushed"] is False
    assert len(older_hub.named("list_sessions")) == 2
    assert older_hub.records == []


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


def test_two_pushes_of_one_meeting_at_once_send_it_once(svc, either_hub):  # noqa: F811
    session = _sample_session()
    threads = [threading.Thread(target=svc.push_session, args=(session,))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(either_hub.records) == len(either_hub.tasks) == 1


# ── More than the hub takes in one record ───────────────────────────


def _long_session(char="x"):
    """A long meeting: 30 full entries of summary, and full lists."""
    session = _sample_session()
    session.summary = "\n".join(
        f"- Point {n} " + f"{char * 9} " * 40 for n in range(30))
    session.action_items_struct = [
        ActionItem(text=f"Item {n} " + f"{char * 9} " * 45) for n in range(20)]
    return session


@pytest.mark.parametrize("char", ["x", "\u00e9", "\u4f1a", "\U0001f600", '"'])
def test_a_long_meeting_is_cut_to_what_the_hub_takes(svc, hub, char):  # noqa: F811
    session = _long_session(char)
    decided = session.decisions_struct[0].decided
    result = svc.push_session(session)
    assert result["session_pushed"] and not result["problem"]
    record = hub.records[0]
    assert record["done"][0].startswith("Point 0")
    # That something is missing can be seen: a line says so, or each does.
    if len(record["done"]) == 30:
        assert all(line.endswith("…") for line in record["done"])
    else:
        assert record["done"][-1] == (
            "The rest of the summary is in Meeting Recorder")
    assert len(record["nextSteps"]) == 20, "each is there, shortened"
    if char == "x":
        assert decided in record["decisions"][0], "decisions stay whole"
    assert len(hub.tasks) == 20
    assert "Item 0 " + f"{char * 9} " * 44 in hub.tasks[0]["description"], (
        "the whole text is with its task")


def test_even_full_lists_of_everything_fit(svc, hub):  # noqa: F811
    session = _long_session("\u4f1a")
    session.decisions_struct = [
        Decision(title=f"D{n} " + "\u4f1a" * 480) for n in range(20)]
    session.open_questions = [
        OpenQuestion(text=f"Q{n} " + "\u4f1a" * 480) for n in range(20)]
    assert svc.push_session(session)["session_pushed"]
    record = hub.records[0]
    assert len(record["decisions"]) == len(record["openQuestions"]) == 20


def test_a_record_that_grew_too_long_is_corrected(svc, hub):  # noqa: F811
    """Field data 2026-12-28: 78 of 216 records were left as they were. The
    hub refused each correction for its size, and only the log said so."""
    session = _sample_session()
    svc.push_session(session)
    session.summary = _long_session().summary
    assert svc.push_session(session)["session_pushed"]
    assert hub.records[0]["version"] == 2
    assert hub.records[0]["done"][0].startswith("Point 0")


def test_a_cut_record_is_not_sent_again(svc, hub):  # noqa: F811
    svc.push_session(_long_session())
    assert svc.push_session(_long_session())["skipped"]


def test_a_short_record_is_not_cut(svc, hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [ActionItem(text="word " * 90)]
    svc.push_session(session)
    assert hub.records[0]["nextSteps"] == [("word " * 90).strip()]


def test_the_summary_is_not_cut_where_that_does_not_help(svc, hub):  # noqa: F811
    session = _sample_session()
    session.summary = "\n".join(f"- Point {n}" for n in range(30))
    session.decisions_struct = [
        Decision(title=f"D{n} " + "word " * 95) for n in range(20)]
    assert svc.push_session(session)["session_pushed"]
    assert hub.records[0]["done"] == [f"Point {n}" for n in range(30)]


def test_action_items_that_are_no_tasks_are_not_the_first_to_be_cut(svc, hub):  # noqa: F811
    """An older meeting has its action items as text only, so the record is
    the one place on the hub that has them."""
    session = _long_session()
    session.action_items_struct = []
    text = "Send the plan " + "word " * 50
    session.action_items = f"- {text}"
    assert svc.push_session(session)["session_pushed"]
    assert hub.records[0]["nextSteps"] == [text.strip()] and not hub.tasks


# ── What a push could not do is said ────────────────────────────────


def test_a_refused_correction_is_reported(svc, hub):  # noqa: F811
    session = _sample_session()
    svc.push_session(session)
    session.summary = "Something else"
    hub.fail["update_session"] = _rpc_tool_error("Not today")
    assert "Not today" in svc.push_session(session)["problem"]


def test_a_refused_task_is_reported(svc, hub):  # noqa: F811
    session = _sample_session()
    hub.fail["create_task"] = _rpc_tool_error("No such status")
    assert "No such status" in svc.push_session(session)["problem"]


def test_a_push_with_nothing_left_to_do_has_no_problem(svc, hub):  # noqa: F811
    assert svc.push_session(_sample_session())["problem"] == ""
    assert svc.push_session(_sample_session())["problem"] == ""


# ── How far a send has got ──────────────────────────────────────────


def _ran(push, *ids, worker=None):
    worker = worker or HubPushWorker(push)
    worker.start_run(ids)
    worker._q.join()
    return worker


def test_a_run_counts_what_arrived_and_says_what_did_not():
    def push(sid):
        if sid == "B":
            raise hps.HubPermanent("too long")
        return "the hub refused 1 of 2 items" if sid == "C" else ""
    p = _ran(push, "A", "B", "C", "D").progress()
    assert (p["total"], p["sent"], p["waiting"]) == (4, 2, 0)
    assert p["failed"] == [
        {"session_id": "B", "reason": "too long"},
        {"session_id": "C", "reason": "the hub refused 1 of 2 items"}]
    assert p["finished_at"]


@pytest.fixture
def timers(monkeypatch):
    """The retries that are waiting, each to be called when it is due."""
    from services import export_worker
    waiting = []
    monkeypatch.setattr(export_worker.threading, "Timer", lambda delay, fn, args: (
        waiting.append(lambda: fn(*args)),
        type("T", (), {"daemon": False, "start": lambda self: None})())[1])
    return waiting


def test_a_run_goes_on_while_a_meeting_waits_to_be_tried_again(timers):
    answers = {"A": [HubTransient("busy"), ""]}

    def push(sid):
        answer = answers[sid].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    worker = _ran(push, "A")
    p = worker.progress()
    assert (p["sent"], p["waiting"], p["finished_at"]) == (0, 1, None)
    timers.pop()()
    worker._q.join()
    p = worker.progress()
    assert (p["sent"], p["waiting"], p["failed"]) == (1, 0, [])
    assert p["finished_at"]


def test_a_meeting_given_up_on_counts_as_failed(monkeypatch):
    from services import export_worker
    monkeypatch.setattr(export_worker, "_RETRY_DELAYS_S", ())

    def push(sid):
        raise HubTransient("unreachable")
    p = _ran(push, "A").progress()
    assert p["failed"] == [{"session_id": "A", "reason": "unreachable"}]
    assert p["finished_at"]


def test_a_failed_meeting_that_arrives_later_no_longer_counts_as_failed():
    fail = [True]

    def push(sid):
        if fail:
            raise hps.HubPermanent("no")
    worker = _ran(push, "A")
    fail.clear()
    worker.enqueue("A")
    worker._q.join()
    p = worker.progress()
    assert (p["sent"], p["failed"]) == (1, [])


def test_other_meetings_do_not_count_in_a_run():
    worker = HubPushWorker(lambda sid: None)
    assert worker.progress() == {
        "total": 0, "sent": 0, "failed": [], "waiting": 0, "finished_at": None}
    _ran(None, "A", "A", " ", worker=worker)
    worker.enqueue("B")
    worker._q.join()
    p = worker.progress()
    assert (p["total"], p["sent"]) == (1, 1)


def test_a_retry_from_before_the_run_does_not_end_it(timers, monkeypatch):
    """The meeting is queued anew by the run, which has its own retries."""
    from services import export_worker
    monkeypatch.setattr(export_worker, "_RETRY_DELAYS_S", (1,))
    pushes = []

    def push(sid):
        pushes.append(sid)
        if len(pushes) < 3:
            raise HubTransient("busy")
    worker = HubPushWorker(push)
    worker.enqueue("A")
    worker._q.join()
    before, = timers
    _ran(None, "A", worker=worker)
    before()
    worker._q.join()
    p = worker.progress()
    assert (p["waiting"], p["failed"], p["finished_at"]) == (1, [], None)
    assert len(pushes) == 2, "the retry of the run is enough"
    timers[1]()
    worker._q.join()
    p = worker.progress()
    assert (p["sent"], p["failed"]) == (1, []) and p["finished_at"]


def test_a_push_under_way_does_not_end_a_run_that_starts():
    begun, go_on = threading.Event(), threading.Event()
    pushes, meanwhile = [], []

    def push(sid):
        pushes.append(sid)
        if len(pushes) == 1:
            begun.set()
            assert go_on.wait(10)
            raise hps.HubPermanent("the old token")
        meanwhile.append(worker.progress())
    worker = HubPushWorker(push)
    worker.enqueue("A")
    assert begun.wait(10)
    worker.start_run(["A"])
    go_on.set()
    worker._q.join()
    assert (meanwhile[0]["failed"], meanwhile[0]["finished_at"]) == ([], None)
    p = worker.progress()
    assert (len(pushes), p["sent"], p["failed"]) == (2, 1, [])


# ── Whose task it is ────────────────────────────────────────────────


def _assigned(svc, hub, owner, session_id="SESS0001"):  # noqa: F811
    session = _sample_session(session_id)
    session.action_items_struct = [ActionItem(
        text="Send cutover checklist", owner=owner, status="open")]
    svc.push_session(session)
    return hub.tasks[-1].get("assignee_person")


@pytest.mark.parametrize("owner", [
    "Sam Poe", "Poe, Sam [EMEA]", "sam poe", "You"])
def test_the_accounts_own_action_is_assigned_to_it(svc, hub, owner):  # noqa: F811
    assert _assigned(svc, hub, owner) == "sam.poe@example.com"
    assert f"Owner: {owner}" in hub.tasks[-1]["description"]


@pytest.mark.parametrize("owner", [
    "", "Sam", "Jane Doe", "Sam Poe / Jane Doe", "Sam Poe Roe", "SPEAKER_01"])
def test_no_one_else_is_assigned_or_told(svc, hub, owner):  # noqa: F811
    """The hub sends an assignee a notice for each task."""
    assert _assigned(svc, hub, owner) is None


@pytest.mark.parametrize("owner, email", [
    ("Sam O'Brien", "sam.obrien@example.com"),
    ("Mary-Jane Doe", "mary-jane.doe@example.com"),
    ("José Poe", "jose_poe@example.com")])
def test_a_name_is_compared_as_an_address_writes_it(
        svc, hub, monkeypatch, owner, email):  # noqa: F811
    import test_hub_push
    monkeypatch.setitem(test_hub_push.ACCOUNT, "email", email)
    assert _assigned(svc, hub, owner) == email


def test_a_task_the_hub_will_not_assign_still_arrives(svc, either_hub):  # noqa: F811
    either_hub.fail["create_task"] = _rpc_tool_error("Not a member of the workspace")
    assert _assigned(svc, either_hub, "Sam Poe") is None
    assert _titles(either_hub) == ["Send cutover checklist"]


def test_one_word_before_the_at_is_not_taken_for_a_name(svc, hub, monkeypatch):  # noqa: F811
    import test_hub_push
    monkeypatch.setitem(test_hub_push.ACCOUNT, "email", "sam@example.com")
    assert _assigned(svc, hub, "Sam") is None
    assert _assigned(svc, hub, "You", "SESS0002") == "sam@example.com"


@pytest.mark.parametrize("answer", [
    _rpc_tool_error("Unknown tool"), _rpc_ok("not JSON"), _rpc_ok("[]"),
    _rpc_ok('{"email": null}'), TimeoutError("timed out")])
def test_a_task_goes_without_an_assignee_when_nobody_can_say(
        svc, hub, monkeypatch, answer):  # noqa: F811
    asked = []

    def ask(req, timeout=None):
        payload = json.loads(req.data)
        if payload["params"]["name"] != "whoami":
            return hub(req, payload)
        asked.append(1)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(hps, "_open_url", ask)
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text=f"Step {n}", owner="Sam Poe", status="open")
        for n in range(3)]
    svc.push_session(session)
    assert [t.get("assignee_person") for t in hub.tasks] == [None] * 3
    assert asked == [1], "asked once, however many tasks there are"


def test_the_account_is_asked_for_once(svc, hub, monkeypatch):  # noqa: F811
    asked = []
    real = svc._call_mcp_tool
    monkeypatch.setattr(svc, "_call_mcp_tool", lambda url, token, tool, *a, **k: (
        asked.append(tool), real(url, token, tool, *a, **k))[1])
    _assigned(svc, hub, "Sam Poe")
    _assigned(svc, hub, "Jane Doe", "SESS0002")
    assert asked.count("whoami") == 1
