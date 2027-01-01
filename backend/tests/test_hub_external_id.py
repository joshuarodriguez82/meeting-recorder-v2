"""The hub is told an id with each meeting and task, and knows a repeat by it.

What a meeting has sent is noted beside it. That note can be lost, and a
second computer does not have it. Everything was then sent again and stood on
the hub twice.
"""
import json
import re

import pytest

from _app_import import _stub_optional_modules

_stub_optional_modules()

from models.extraction import ActionItem  # noqa: E402
from services import hub_push_service as hps  # noqa: E402
from services.hub_push_service import HubPermanent, HubTransient  # noqa: E402
from test_hub_once import Hub, _lost, _titles, hub, older_hub  # noqa: E402,F401
from test_hub_push import _patch_http, _rpc_ok, _rpc_tool_error, _sample_session  # noqa: E402
from test_hub_push_ledger import svc  # noqa: E402,F401


def _forget(svc):  # noqa: F811
    """All notes are gone, or this is another computer."""
    for note in svc._dir.glob("session_*.hub.json"):
        note.unlink()
    bindings = json.loads(svc._path.read_text())
    for binding in bindings.values():
        binding.pop("pushed_sessions", None)
    svc._path.write_text(json.dumps(bindings))
    svc._records_cache.clear()
    svc._earlier.clear()


def _names(hub):  # noqa: F811
    return [n for n, _ in hub.used]


@pytest.fixture
def session():
    return _sample_session()


# ── The id ──────────────────────────────────────────────────────────


def test_each_meeting_and_task_has_its_own_id(svc, hub):  # noqa: F811
    first, second = _sample_session(), _sample_session("SESS0002")
    first.action_items_struct.append(ActionItem(text="Book the room"))
    svc.push_session(first)
    svc.push_session(second)
    records = [a["external_id"] for a in hub.named("record_session")]
    tasks = [a["external_id"] for a in hub.named("create_task")]
    assert records == ["meeting-recorder:SESS0001", "meeting-recorder:SESS0002"]
    assert len(set(tasks)) == 3
    assert all(re.fullmatch(r"meeting-recorder:SESS000[12]:t[0-9a-f]{16}", t)
               for t in tasks), "nothing of what the meeting says"


def test_the_same_action_written_differently_keeps_its_id():
    """An owner, a date or a full stop is no other action."""
    ids = {hps._task_id("S1", hps._item_fingerprint(t))
           for t in ("Book the room", "book  the room.")}
    assert len(ids) == 1


def test_a_record_of_the_largest_size_still_goes(svc, hub):  # noqa: F811
    session = _sample_session()
    session.summary = "\n".join(f"- Point {n} " + "word " * 90 for n in range(30))
    assert svc.push_session(session)["problem"] == ""
    assert len(hub.records) == 1


# ── The note is lost ────────────────────────────────────────────────


def test_without_the_note_nothing_is_there_twice(svc, hub, session):  # noqa: F811
    svc.push_session(session)
    _forget(svc)
    result = svc.push_session(session)
    assert len(hub.records) == len(hub.tasks) == 1
    assert result["tasks_created"] == 0 and result["problem"] == ""
    hub.used.clear()
    assert svc.push_session(session)["skipped"] is True
    assert hub.used == []


def test_without_the_note_a_change_still_arrives(svc, hub, session):  # noqa: F811
    svc.push_session(session)
    _forget(svc)
    session.summary = "- Changed"
    session.action_items_struct.append(ActionItem(text="Book the room"))
    assert svc.push_session(session)["tasks_created"] == 1
    assert hub.records[0]["done"] == ["Changed"]
    assert _titles(hub) == ["Send cutover checklist", "Book the room"]
    session.summary = "- Changed again"
    svc.push_session(session)
    assert hub.records[0]["done"] == ["Changed again"]
    assert len(hub.records) == 1


def test_a_record_edited_on_the_hub_is_left_alone(svc, hub, session):  # noqa: F811
    svc.push_session(session)
    hub.records[0].update(done=["Edited by hand"], version=2)
    _forget(svc)
    session.summary = "- Changed"
    svc.push_session(session)
    assert hub.records[0]["done"] == ["Edited by hand"]
    assert len(hub.records) == 1


def test_people_and_links_added_on_the_hub_are_kept(svc, hub, session):  # noqa: F811
    """The rest of the record still says what the app would say."""
    svc.push_session(session)
    people = [{"name": "Jane Doe"}, {"name": "Rick Roe"}]
    links = [*hub.records[0]["links"], {"system": "jira", "id": "ACME-1"}]
    hub.records[0].update(attendees=people, links=links, version=2)
    _forget(svc)
    assert svc.push_session(session)["problem"] == ""
    assert hub.records[0]["attendees"] == people
    assert hub.records[0]["links"] == links
    assert hub.named("update_session") == []


def test_they_are_kept_at_the_next_change_too(svc, hub, session):  # noqa: F811
    svc.push_session(session)
    people = [{"name": "Jane Doe"}]
    hub.records[0].update(attendees=people, version=2)
    _forget(svc)
    svc.push_session(session)
    session.summary = "- Changed"
    assert "left as it is" in svc.push_session(session)["problem"]
    assert hub.records[0]["attendees"] == people


def test_it_is_still_reported_when_the_push_breaks_off(svc, hub, session):  # noqa: F811
    svc.push_session(session)
    hub.records[0].update(done=["Edited by hand"], version=2)
    session.summary = "- Changed"
    session.action_items_struct.append(ActionItem(text="Book the room"))
    hub.fail["create_task"] = TimeoutError("timed out")
    _lost(svc, session)
    result = svc.push_session(session)
    assert "left as it is" in result["problem"] and result["tasks_created"] == 1
    assert svc.push_session(session)["skipped"] is True


def test_a_change_that_is_not_made_is_reported_once(svc, hub, session):  # noqa: F811
    """Corrected by this app before or edited by somebody: the version does
    not tell, so the record is left and the push says so."""
    svc.push_session(session)
    session.summary = "- Changed once"
    svc.push_session(session)
    _forget(svc)
    session.summary = "- Changed twice"
    result = svc.push_session(session)
    assert hub.records[0]["done"] == ["Changed once"]
    assert "left as it is" in result["problem"]
    assert result["session_pushed"] is False
    assert svc.push_session(session)["skipped"] is True


def test_a_record_corrected_before_can_be_corrected_again(svc, hub, session):  # noqa: F811
    svc.push_session(session)
    session.summary = "- Changed once"
    svc.push_session(session)
    _forget(svc)
    svc.push_session(session)
    session.summary = "- Changed twice"
    svc.push_session(session)
    assert hub.records[0]["done"] == ["Changed twice"]
    assert len(hub.records) == 1


def test_a_new_task_names_the_record_that_was_there(svc, hub, session):  # noqa: F811
    svc.push_session(session)
    _forget(svc)
    session.action_items_struct.append(ActionItem(text="Book the room"))
    svc.push_session(session)
    assert "Meeting: [[S-1]]" in hub.tasks[1]["description"]


def test_a_record_that_is_there_and_not_shown_is_tried_again(svc, hub):  # noqa: F811
    session = _sample_session()
    hub.lose = "record_session"
    _lost(svc, session)
    hub.fail["list_sessions"] = _rpc_ok('{"items": []}')
    result = svc.push_session(session)
    assert result["problem"] and not result["session_pushed"]
    assert svc.push_session(session)["problem"] == ""
    assert len(hub.records) == len(hub.tasks) == 1


# ── An answer is lost ───────────────────────────────────────────────


@pytest.mark.parametrize("tool", ["record_session", "create_task"])
@pytest.mark.parametrize("arrived", [True, False])
def test_what_got_no_answer_is_sent_again_with_its_id(svc, hub, tool, arrived):  # noqa: F811
    session = _sample_session()
    if arrived:
        hub.lose = tool
    else:
        hub.fail[tool] = TimeoutError("timed out")
    _lost(svc, session)
    hub.used.clear()
    result = svc.push_session(session)
    assert _names(hub)[0] == tool, "no search through lists first"
    assert "list_tasks" not in _names(hub)
    assert len(hub.records) == len(hub.tasks) == 1
    assert result["problem"] == ""
    assert svc.push_session(session)["skipped"] is True


def test_a_task_that_was_on_its_way_without_an_id_is_looked_up(svc, hub):  # noqa: F811
    """Noted by a version that sent none: its id would not be known."""
    session = _sample_session()
    hub.ids = False
    hub.lose = "create_task"
    _lost(svc, session)
    hub.ids = True
    svc.push_session(session)
    assert len(hub.tasks) == 1


# ── Sent by a version that gave no id ───────────────────────────────


def test_a_meeting_sent_without_ids_is_found_and_not_doubled(svc, hub):  # noqa: F811
    session = _sample_session()
    hub.ids = False
    svc.push_session(session)
    hub.ids = True
    _forget(svc)
    session.summary = "- Changed"
    result = svc.push_session(session)
    assert len(hub.records) == len(hub.tasks) == 1
    assert hub.records[0]["done"] == ["Changed"]
    assert result["tasks_created"] == 0
    assert svc.push_session(session)["skipped"] is True


def test_a_new_action_of_a_meeting_sent_without_ids_arrives(svc, hub):  # noqa: F811
    """The record lists the actions that went with it."""
    session = _sample_session()
    long = "Send the slides on the cutover timing to the network team " * 4
    session.action_items_struct = [
        ActionItem(text="Book the room.", owner="Jane Doe"),
        ActionItem(text=f"Note: {long}".strip()),
        ActionItem(text="Call the carrier")]
    session.summary = "\n".join(f"- Point {n} " + "word " * 90 for n in range(30))
    hub.ids = False
    svc.push_session(session)
    assert hub.records[0]["nextSteps"][1].endswith("…"), "it was shortened"
    hub.ids = True
    _forget(svc)
    session.action_items_struct[0].owner = "Rick Roe"
    session.action_items_struct.append(ActionItem(text="Book the room again"))
    result = svc.push_session(session)
    assert result["tasks_created"] == 1
    assert _titles(hub)[3:] == ["Book the room again"]


def _sent_without_ids(svc, hub, session):  # noqa: F811
    hub.ids = False
    svc.push_session(session)
    hub.ids = True
    _forget(svc)


def test_more_actions_than_a_record_lists_are_not_doubled(svc, hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text=f"Step {n}", owner="Jane Doe") for n in range(25)]
    _sent_without_ids(svc, hub, session)
    assert "more action items" in hub.records[0]["nextSteps"][-1]
    assert svc.push_session(session)["tasks_created"] == 0
    assert len(hub.tasks) == 20


def test_an_action_reworded_in_the_record_is_not_doubled(svc, hub):  # noqa: F811
    session = _sample_session()
    _sent_without_ids(svc, hub, session)
    hub.records[0].update(nextSteps=["Something else"], version=2)
    assert svc.push_session(session)["tasks_created"] == 0
    assert len(hub.tasks) == 1


def test_an_action_of_a_speaker_named_since_is_not_doubled(svc, hub):  # noqa: F811
    from models.speaker import Speaker
    session = _sample_session()
    session.speakers = {"SPEAKER_03": Speaker("SPEAKER_03", "")}
    session.action_items_struct = [
        ActionItem(text="Send SPEAKER_03 the plan", owner="SPEAKER_03")]
    _sent_without_ids(svc, hub, session)
    session.speakers["SPEAKER_03"].display_name = "Jane Doe"
    svc.push_session(session)
    assert len(hub.tasks) == 1


@pytest.mark.parametrize("line", ["Meeting: SESS0001", "Source session: SESS0001"])
def test_a_task_that_names_the_meeting_by_its_number_is_found(svc, hub, line):  # noqa: F811
    """As versions wrote that did not know the number of the record."""
    session = _sample_session()
    _sent_without_ids(svc, hub, session)
    hub.records[0].update(nextSteps=["Something else"], version=2)
    hub.tasks[0]["description"] = f"Owner: Jane Doe\n{line}"
    svc.push_session(session)
    assert len(hub.tasks) == 1


def test_a_new_action_that_ends_like_another_arrives(svc, hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct = [ActionItem(text="Carrier: confirm the date")]
    _sent_without_ids(svc, hub, session)
    session.action_items_struct.append(ActionItem(text="Confirm the date"))
    svc.push_session(session)
    assert _titles(hub) == ["Carrier: confirm the date", "Confirm the date"]


def test_sending_all_past_meetings_reads_the_list_once(svc, hub):  # noqa: F811
    for n in range(5):
        svc.push_session(_sample_session(f"SESS000{n}"))
    assert len(hub.named("list_sessions")) == 1
    assert len(hub.records) == 5
    # And what was sent in between is known, too.
    session = _sample_session("SESS0003")
    session.summary = "- Changed"
    svc.push_session(session)
    assert [r["done"] for r in hub.records].count(["Changed"]) == 1


@pytest.mark.parametrize("answer", [_rpc_ok("Something else"), TimeoutError("x")])
def test_while_the_list_cannot_be_read_a_meeting_waits(svc, hub, answer):  # noqa: F811
    hub.ids = False
    svc.push_session(_sample_session())
    hub.ids = True
    _forget(svc)
    hub.used.clear()
    hub.fail["list_sessions"] = answer
    with pytest.raises(HubTransient):
        svc.push_session(_sample_session())
    assert _names(hub) == ["list_sessions"], "nothing was sent"
    svc.push_session(_sample_session())
    assert len(hub.records) == len(hub.tasks) == 1


def test_settings_say_why_a_meeting_waits(svc, hub):  # noqa: F811
    hub.fail["list_sessions"] = _rpc_ok("Something else")
    with pytest.raises(HubTransient):
        svc.push_session(_sample_session())
    [binding] = svc.bindings_with_token_state().values()
    assert "list of meetings could not be read" in binding["last_push_result"]


def test_a_refused_task_does_not_hide_that_the_record_is_left(svc, hub, session):  # noqa: F811
    svc.push_session(session)
    hub.records[0].update(done=["Edited by hand"], version=2)
    session.summary = "- Changed"
    session.action_items_struct.append(ActionItem(text="Book the room"))
    hub.fail["create_task"] = _rpc_tool_error("No such status")
    problem = svc.push_session(session)["problem"]
    assert "left as it is" in problem and "No such status" in problem


# ── A hub that knows no ids ─────────────────────────────────────────


def test_an_older_hub_gets_everything_without_an_id(svc, older_hub):  # noqa: F811
    session = _sample_session()
    session.action_items_struct[0].owner = "Sam Poe"
    result = svc.push_session(session)
    assert result["session_pushed"] and result["tasks_created"] == 1
    assert result["problem"] == ""
    assert older_hub.tasks[0]["assignee_person"] == "sam.poe@example.com"


def test_the_refusal_of_a_library_that_checks_first_is_understood(svc, monkeypatch):  # noqa: F811
    """Called directly, the hub's MCP library refuses the field itself."""
    fake = Hub(ids=False)
    fake._unknown = lambda args, tool: None if "external_id" not in args else (
        _rpc_tool_error(
            "MCP error -32602: Input validation error: Invalid arguments for "
            f'tool {tool}: [{{"code": "unrecognized_keys", '
            '"keys": ["external_id"], "path": []}]'))
    _patch_http(monkeypatch, fake)
    svc.push_session(_sample_session())
    assert len(fake.records) == len(fake.tasks) == 1


def test_an_id_that_belongs_to_something_hidden_makes_no_second_one(svc, hub):  # noqa: F811
    hub.fail["record_session"] = _rpc_tool_error(
        "Conflict: This external_id already belongs to an item that you "
        "cannot read. Use another one.")
    with pytest.raises(HubPermanent):
        svc.push_session(_sample_session())
    assert hub.records == []
