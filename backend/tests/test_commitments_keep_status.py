"""A mark on a commitment outlives reading the meeting again.

The extractor gives every commitment a new id and "awaiting", so writing
its list over the old one undid every mark the moment a meeting was
processed a second time.
"""

from types import SimpleNamespace

import pytest

from services.commitments_service import Commitment, CommitmentsService
from test_boot_smoke import isolated_server  # noqa: F401


def said(cid, description, quote="", **over):
    return Commitment(**{
        "commitment_id": cid, "session_id": "s1", "owner": "Jane Doe",
        "side": "internal", "description": description, "quote": quote,
        "timestamp_seconds": 1.0, "due_date_iso": "", "created_at": "",
        "status": "awaiting", **over,
    })


@pytest.fixture
def store(tmp_path):
    return CommitmentsService(SimpleNamespace(recordings_dir=tmp_path))


def states(store):
    return {c.description: c.status for c in store.list_for_session("s1")}


def test_a_mark_stays_when_the_meeting_is_read_again(store):
    store.renew_session_commitments("s1", [
        said("a", "Send the diagram"), said("b", "Book the room"), said("c", "Call Acme"),
    ])
    store.update_status("a", "delivered", "sent by mail")
    store.update_status("b", "dismissed")
    marked = store.list_for_session("s1")[0]

    store.renew_session_commitments("s1", [
        said("x", "Call Acme"), said("y", "send the  diagram."), said("z", "Book the room"),
    ])
    assert states(store) == {
        "Call Acme": "awaiting", "send the  diagram.": "delivered", "Book the room": "dismissed",
    }
    again = next(c for c in store.list_for_session("s1") if c.status == "delivered")
    assert (again.commitment_id, again.resolved_at, again.resolved_note) == (
        "a", marked.resolved_at, "sent by mail")


def test_the_same_words_said_are_the_same_promise(store):
    quote = "I will get you the revised diagram by Friday."
    store.renew_session_commitments("s1", [said("a", "Send the diagram", quote)])
    store.update_status("a", "delivered")
    store.renew_session_commitments("s1", [
        said("x", "Send the revised network diagram", quote)])
    assert states(store) == {"Send the revised network diagram": "delivered"}


def test_one_mark_is_not_given_to_two(store):
    store.renew_session_commitments("s1", [said("a", "Send it", "We will send both.")])
    store.update_status("a", "delivered")
    store.renew_session_commitments("s1", [
        said("x", "Send the diagram", "We will send both."),
        said("y", "Send it", "We will send both."),
    ])
    assert states(store) == {"Send the diagram": "awaiting", "Send it": "delivered"}


def test_someone_elses_promise_in_the_same_words_is_another(store):
    store.renew_session_commitments("s1", [said("a", "Send the notes")])
    store.update_status("a", "delivered")
    store.renew_session_commitments("s1", [said("x", "Send the notes", owner="John Roe")])
    assert states(store) == {"Send the notes": "awaiting"}


def test_no_words_match_nothing(store):
    store.renew_session_commitments("s1", [said("a", "", "")])
    store.update_status("a", "dismissed")
    store.renew_session_commitments("s1", [said("x", "", "")])
    assert states(store) == {"": "awaiting"}


def test_naming_the_speaker_keeps_the_mark(store):
    store.renew_session_commitments("s1", [said("a", "Send the notes", owner="SPEAKER_01")])
    store.update_status("a", "delivered")
    store.renew_session_commitments("s1", [said("x", "Send the notes")])
    assert states(store) == {"Send the notes": "delivered"}


@pytest.mark.parametrize("path", ["processing", "route"])
def test_both_ways_to_read_a_meeting_again_keep_marks(
        path, isolated_server, monkeypatch):  # noqa: F811
    import asyncio

    from routers.commitments import extract_session_commitments
    server = isolated_server
    monkeypatch.setattr(server, "svc", server.Services())
    server.svc.load_settings()
    server.svc.summarizer = object()
    store = server.svc.commitments_svc
    store.replace_session_commitments("s1", [said("a", "Send the diagram")])
    store.update_status("a", "delivered")
    session = SimpleNamespace(session_id="s1", client="", notes="", segments=[])
    monkeypatch.setattr(server.svc.session_svc, "load_full", lambda sid: session)
    monkeypatch.setattr(server, "_llm_notes", lambda s: "")

    async def found(*a, **k):
        return [said("x", "Send the diagram")]
    monkeypatch.setattr(server, "extract_commitments_from_session", found)
    if path == "processing":
        asyncio.run(server._auto_extract_commitments(session))
    else:
        asyncio.run(extract_session_commitments("s1"))
    assert states(store) == {"Send the diagram": "delivered"}
