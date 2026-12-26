"""What a meeting record says on the Context Hub, and correcting one that
is there already.

Seen on the first real push, 2026-12-26: headings arrived as
``*Date:** Monday``, 11 of 12 summaries ended at their 30th line, and a
meeting held at 11:01 local time was filed under 11:01 UTC.
"""

import datetime
import json
import time

import pytest

from _app_import import _stub_optional_modules

_stub_optional_modules()

from models.extraction import ActionItem  # noqa: E402
from services.hub_push_service import (  # noqa: E402
    _build_session_payload, _summary_lines)
from test_hub_push import _patch_http, _rpc_ok, _sample_session  # noqa: E402
from test_hub_push_ledger import svc  # noqa: E402,F401


SUMMARY = """## Meeting Summary

**Date:** Monday, 21 December 2026
- **Jane Doe** (Acme): presenter
* *Personal and logistics*

**1. Procurement path**

---
| Owner | Action |
|---|:---|
| Rick Roe | Send the plan |

2. A numbered point with snake_case_name and 2 * 3 * 4
"""


def test_a_summary_arrives_as_plain_text():
    assert _summary_lines(SUMMARY) == [
        "Date: Monday, 21 December 2026",
        "Jane Doe (Acme): presenter",
        "Personal and logistics:",
        "1. Procurement path:",
        "Owner | Action",
        "Rick Roe | Send the plan",
        "A numbered point with snake_case_name and 2 * 3 * 4",
    ]


def test_a_long_summary_arrives_whole():
    text = "\n".join(
        f"**Topic {t}**\n" + "\n".join(
            f"- Point {t}.{p} about the cutover" for p in range(9))
        for t in range(8))
    lines = _summary_lines(text)
    assert len(lines) <= 30 and max(map(len, lines)) <= 500
    joined = " ".join(lines)
    for t in range(8):
        assert f"Topic {t}: Point {t}.0 about" in joined
        for p in range(9):
            assert f"Point {t}.{p} about the cutover" in joined


def test_a_summary_that_cannot_fit_says_so():
    lines = _summary_lines("\n".join("- " + "x" * 400 for _ in range(50)))
    assert len(lines) == 30
    assert lines[-1] == "21 more lines are in Meeting Recorder"


@pytest.fixture
def four_hours_behind_utc(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("the time zone can't be set for a test on Windows")
    monkeypatch.setenv("TZ", "America/Puerto_Rico")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_a_local_start_is_sent_as_the_moment_it_was(four_hours_behind_utc):
    session = _sample_session()
    session.started_at = datetime.datetime(2026, 12, 18, 11, 1)
    args = _build_session_payload(session, "ws-personal", "P-10")
    assert args["started_at"] == "2026-12-18T15:01:00Z"


# ── Correcting a record that is there ───────────────────────────────


def _record(session_id="SESS0001", rid="S-99", version=1):
    """A row of the hub's own list_sessions reply, content replaced."""
    return {
        "projectId": "P-10", "tool": "other", "kind": "meeting",
        "startedAt": "2026-12-16T14:00:00Z", "endedAt": "2026-12-16T14:45:00Z",
        "goal": "Meeting (Contact Center): Acme Cutover Readiness",
        "done": ["*Date:** Monday"], "decisions": ["Use blue/green routing"],
        "files": [], "commits": [], "openQuestions": [], "nextSteps": [],
        "artifacts": [],
        "links": [{"system": "other", "id": f"meeting-recorder:{session_id}"}],
        "visibility": "members", "wsId": "ws-personal", "id": rid,
        "authorSub": "sub", "authorEmail": "user@example.com",
        "scan": {"status": "pending", "findings": []},
        "createdAt": "2026-12-26T13:11:24.071Z", "version": version,
    }


class _Hub:
    def __init__(self, records):
        self.records, self.used, self.structured = records, [], False

    def __call__(self, req, payload):
        params = payload.get("params") or {}
        name, args = params.get("name"), params.get("arguments") or {}
        if name == "use_tool":
            name, args = args.get("name"), args.get("arguments") or {}
        self.used.append((name, args))
        if name == "list_sessions":
            reply = {"items": self.records}
            if not self.structured:
                return _rpc_ok(json.dumps(reply))
            answer = _rpc_ok("13 sessions, newest first")
            body = json.loads(answer._body)
            body["result"]["structuredContent"] = reply
            answer._body = json.dumps(body).encode()
            return answer
        return _rpc_ok("Saved OK")

    def named(self, name):
        return [a for n, a in self.used if n == name]


def _changed_since_it_was_sent(svc, monkeypatch, *records):  # noqa: F811
    hub = _Hub(list(records))
    _patch_http(monkeypatch, hub)
    session = _sample_session()
    svc.push_session(session)
    hub.used.clear()
    session.summary = "- The plan was changed"
    return hub, session


@pytest.mark.parametrize("structured", [False, True])
def test_a_changed_meeting_corrects_its_record(
        svc, monkeypatch, structured):  # noqa: F811
    hub, session = _changed_since_it_was_sent(
        svc, monkeypatch, _record("OTHER", "S-98"), _record())
    hub.structured = structured
    svc.push_session(session, force=True)
    assert hub.named("record_session") == []
    [sent] = hub.named("update_session")
    assert (sent["session_id"], sent["version"]) == ("S-99", 1)
    assert sent["done"] == ["The plan was changed"]
    assert not {"kind", "tool", "project_id"} & set(sent)
    # And once: nothing is left to correct.
    hub.used.clear()
    svc.push_session(session, force=True)
    assert hub.used == []


def test_a_record_can_be_corrected_again(svc, monkeypatch):  # noqa: F811
    hub, session = _changed_since_it_was_sent(svc, monkeypatch, _record())
    svc.push_session(session, force=True)
    hub.records = [_record(version=2)]
    session.summary = "- And changed again"
    svc.push_session(session, force=True)
    assert [a["version"] for a in hub.named("update_session")] == [1, 2]


def test_a_record_someone_edited_on_the_hub_is_left_alone(
        svc, monkeypatch):  # noqa: F811
    hub, session = _changed_since_it_was_sent(
        svc, monkeypatch, _record(version=2))
    svc.push_session(session, force=True)
    assert hub.named("update_session") == hub.named("record_session") == []


def test_a_record_deleted_on_the_hub_stays_deleted(
        svc, monkeypatch):  # noqa: F811
    hub, session = _changed_since_it_was_sent(svc, monkeypatch)
    svc.push_session(session, force=True)
    assert hub.named("update_session") == hub.named("record_session") == []


def test_no_second_record_when_the_list_is_not_understood(
        svc, monkeypatch):  # noqa: F811
    hub, session = _changed_since_it_was_sent(svc, monkeypatch, _record())
    session.action_items_struct.append(ActionItem(text="Book the room"))
    good, hub.records = hub.records, None
    svc.push_session(session, force=True)
    assert hub.named("record_session") == hub.named("update_session") == []
    assert [t["title"] for t in hub.named("create_task")] == ["Book the room"]
    hub.records = good
    svc.push_session(session, force=True)
    assert len(hub.named("update_session")) == 1
