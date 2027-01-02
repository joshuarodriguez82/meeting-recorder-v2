"""Context Hub push sends each meeting record, task and decision once.

Before the push ledger, the per-item record was dropped as soon as a push
finished, so a forced sync re-created every task and decision on the hub,
and a re-processed meeting was skipped whole, so an action item it added
never reached the hub. These tests pin the ledger: what the hub already
holds is read per item, kept after success, and migrated from the
records earlier builds wrote.
"""

import json

import pytest

from _app_import import _stub_optional_modules

_stub_optional_modules()

from models.extraction import ActionItem, Decision  # noqa: E402
from services import hub_push_service as hps  # noqa: E402
from services.hub_push_service import HubPushService  # noqa: E402
from test_hub_push import TOKEN, _patch_http, _rpc_ok, _sample_session  # noqa: E402


@pytest.fixture
def svc(tmp_path, monkeypatch):
    store = {}
    monkeypatch.setattr(hps.secrets, "set_secret", lambda k, v: store.__setitem__(k, v) or True)
    monkeypatch.setattr(hps.secrets, "get_secret", lambda k: store.get(k, ""))
    monkeypatch.setattr(
        hps, "_open_url",
        lambda req, timeout=None: _rpc_ok("Workspace `ws-personal` | personal | visibility: private"),
    )
    s = HubPushService(tmp_path)
    s.bind(
        "acme", "contact center",
        hub_url="https://hub.example.com",
        workspace_id="ws-personal",
        project_id="P-10",
        token=TOKEN,
    )
    return s


def _a_hub():
    """Lists the meetings it was sent, each as never changed since."""
    records = []

    def hub(req, payload):
        params = payload.get("params") or {}
        args = params.get("arguments") or {}
        if params.get("name") == "record_session":
            records.append({
                "id": f"S-{len(records) + 1}", "version": 1, "kind": "meeting",
                "externalId": args["external_id"], "links": args["links"]})
        if args.get("name") == "list_sessions":
            return _rpc_ok(json.dumps({"items": records}))
        if params.get("name") == "use_tool":  # bind() checks the workspace kind
            return _rpc_ok(
                "Workspace `ws-personal` | personal | visibility: private")
        return _rpc_ok("Saved OK")
    return hub


@pytest.fixture
def calls(monkeypatch):
    return _patch_http(monkeypatch, _a_hub())


def _names(calls):
    """The hub tools called, also those that go through use_tool."""
    params = [c["body"]["params"] for c in calls]
    return [p["arguments"]["name"] if p["name"] == "use_tool" else p["name"]
            for p in params]


def _binding(svc):
    data = json.loads((svc._path).read_text())
    return data[hps.scope_key("acme", "contact center")]


def test_forced_sync_of_unchanged_meeting_sends_nothing(svc, calls):
    session = _sample_session()
    svc.push_session(session)
    calls.clear()

    result = svc.push_session(session, force=True)

    assert calls == []
    assert result["skipped"] is True
    assert result["tasks_created"] == 0


def test_reprocessed_meeting_sends_only_the_new_action_item(svc, calls):
    session = _sample_session()
    svc.push_session(session)
    calls.clear()

    session.action_items_struct = list(reversed(session.action_items_struct)) + [
        ActionItem(text="Book the rollback rehearsal", owner="Ann Poe", status="open"),
    ]
    result = svc.push_session(session)

    # Its next steps say more now, so the record is corrected as well.
    assert _names(calls) == ["list_sessions", "update_session", "create_task"]
    assert calls[-1]["body"]["params"]["arguments"]["title"] == "Book the rollback rehearsal"
    assert result["tasks_created"] == 1


def test_reordered_items_are_not_sent_again(svc, calls):
    session = _sample_session()
    session.action_items_struct.append(
        ActionItem(text="Confirm carrier port date", owner="Bo Noh", status="open")
    )
    svc.push_session(session)
    calls.clear()

    session.action_items_struct = list(reversed(session.action_items_struct))
    assert svc.push_session(session, force=True)["skipped"] is True
    assert calls == []


def test_owner_or_due_change_or_reworded_spacing_is_the_same_task(svc, calls):
    session = _sample_session()
    svc.push_session(session)
    calls.clear()

    session.action_items_struct[0] = ActionItem(
        text="  send  CUTOVER checklist. ", owner="Ann Poe", due="2026-12-22", status="open"
    )
    svc.push_session(session, force=True)
    assert "create_task" not in _names(calls)


def test_a_push_corrects_the_record_only_when_summary_changed(svc, calls):
    session = _sample_session()
    svc.push_session(session)
    calls.clear()

    session.summary = "- Reviewed telephony cutover plan\n- Moved rollback window to Sunday"
    svc.push_session(session)
    assert _names(calls) == ["list_sessions", "update_session"]
    svc.push_session(session)
    svc.push_session(session, force=True)
    assert len(calls) == 2


def test_new_decision_after_reprocess_goes_into_the_record_once(svc, calls):
    session = _sample_session()
    svc.push_session(session)
    calls.clear()

    session.decisions_struct.append(Decision(title="Freeze changes", decided="No changes after Thursday"))
    svc.push_session(session)
    assert _names(calls) == ["list_sessions", "update_session"]

    calls.clear()
    svc.push_session(session)
    svc.push_session(session, force=True)
    assert calls == []


def test_ledger_survives_success_and_rebind_to_same_target(svc, calls):
    session = _sample_session()
    svc.push_session(session)
    [entry] = json.loads(
        (svc._dir / "session_SESS0001.hub.json").read_text()).values()
    assert entry["session"] and len(entry["tasks"]) == 1

    svc.bind(
        "acme", "contact center",
        hub_url="https://hub.example.com",
        workspace_id="ws-personal",
        project_id="P-10",
        token=TOKEN,
    )
    calls.clear()
    assert svc.push_session(session, force=True)["skipped"] is True
    assert calls == []


def test_session_pushed_by_an_earlier_build_is_not_duplicated(svc, calls):
    # An earlier build left only pushed_sessions behind, with no per-item record.
    path = svc._path
    data = json.loads(path.read_text())
    b = data[hps.scope_key("acme", "contact center")]
    b["pushed_sessions"] = ["SESS0001"]
    b.pop("pushed_items", None)
    path.write_text(json.dumps(data))

    assert svc.push_session(_sample_session(), force=True)["skipped"] is True
    assert calls == []


@pytest.mark.parametrize("marks", ["index", "legacy_fingerprint"])
def test_interrupted_push_from_an_earlier_build_resumes_without_duplicates(svc, calls, marks):
    session = _sample_session()
    session.action_items_struct.append(
        ActionItem(text="Confirm carrier port date", owner="Bo Noh", status="open")
    )
    first = session.action_items_struct[0]
    done = 0 if marks == "index" else hps._legacy_item_fingerprint(
        first.text, first.owner, first.due
    )
    path = svc._path
    data = json.loads(path.read_text())
    b = data[hps.scope_key("acme", "contact center")]
    b["pushed_steps"] = {"SESS0001": {"session": True, "tasks": [done], "memories": []}}
    path.write_text(json.dumps(data))

    svc.push_session(session)

    sent = [c["body"]["params"] for c in calls]
    assert [s["name"] for s in sent] == ["create_task"]
    assert sent[0]["arguments"]["title"] == "Confirm carrier port date"


def test_nothing_new_needs_no_token_on_this_device(svc, calls, monkeypatch):
    session = _sample_session()
    svc.push_session(session)
    monkeypatch.setattr(hps.secrets, "get_secret", lambda k: "")
    calls.clear()
    assert svc.push_session(session)["skipped"] is True
    assert calls == []


def test_every_meeting_of_a_large_library_is_sent_once(svc, calls):
    """The notes of all meetings were in one list of 500. Sending 501
    dropped the first, and the second round sent every one again."""
    sessions = [_sample_session(f"S{i:04}") for i in range(503)]
    for session in sessions:
        session.action_items_struct = []
        session.decisions_struct = []
        svc.push_session(session)
    assert _names(calls) == ["list_sessions"] + ["record_session"] * 503
    calls.clear()
    assert all(svc.push_session(s, force=True)["skipped"] for s in sessions)
    assert calls == []
    [entry] = svc.bindings_with_token_state().values()
    assert entry["pushed_count"] == 503


def test_one_refused_item_does_not_keep_the_others(svc, monkeypatch):
    from test_hub_push import _rpc_tool_error
    session = _sample_session()
    session.action_items_struct = [
        ActionItem(text=text, owner="", status="open")
        for text in ("First", "Refused", "Third")]

    others = _a_hub()

    def hub(req, payload):
        if payload["params"]["arguments"].get("title") == "Refused":
            return _rpc_tool_error("title is not allowed")
        return others(req, payload)
    calls = _patch_http(monkeypatch, hub)
    result = svc.push_session(session)
    assert (result["tasks_created"], result["refused"]) == (2, 1)
    assert "1 of 3 items refused" in _binding(svc)["last_push_result"]

    calls.clear()
    with pytest.raises(hps.HubPermanent, match="not allowed"):
        svc.push_session(session)
    assert _names(calls) == ["create_task"], "only the refused one is tried again"


def test_an_unreadable_note_does_not_send_everything_again(svc, calls):
    session = _sample_session()
    svc.push_session(session)
    (svc._dir / "session_SESS0001.hub.json").write_text("{ cut off")
    calls.clear()
    assert svc.push_session(session, force=True)["skipped"] is True
    assert calls == []


def test_the_note_goes_with_the_meeting(svc, calls, tmp_path):
    from services.session_service import SessionService
    session = _sample_session()
    svc.push_session(session)
    note = tmp_path / "session_SESS0001.hub.json"
    assert note.exists()
    library = SessionService(str(tmp_path))
    assert library.list_sessions() == [], "it is not a session itself"
    library.save(session)
    library.delete("SESS0001")
    assert not note.exists()
