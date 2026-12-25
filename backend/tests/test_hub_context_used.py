"""
Where what the Context Hub knows about a client is used.

It was shown in Settings as read by the Prep Brief and the Live
Co-Pilot, but only a typed question and one of the two briefs asked for
it, and that one only for a client with meetings here.
"""
import asyncio
from types import SimpleNamespace

import pytest

from models.session import Session
from test_boot_smoke import isolated_server  # noqa: F401

FACT = "The pilot starts on the ninth"


class _Model:
    """Keeps what it is asked with, and answers."""
    def __init__(self):
        self.asked = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        async def answer(*args, **kwargs):
            self.asked.append((name, repr((args, kwargs))))
            return {} if name == "coach_tick" else "An answer"
        return answer


@pytest.fixture
def app(isolated_server, monkeypatch):  # noqa: F811
    server = isolated_server
    monkeypatch.setattr(server, "svc", server.Services())
    server.svc.load_settings()
    server.svc.summarizer = server.svc.live_summarizer = _Model()
    pulls = []

    def pull(client, project="", **kwargs):
        pulls.append(client)
        return FACT if client == "Acme" else ""
    monkeypatch.setattr(server.svc.hub_push_svc, "pull_project_context", pull)
    server.pulls = pulls
    return server


@pytest.fixture
def call(app, monkeypatch):
    session = Session("S1")
    session.client = "Acme"
    line = {"text": "Hello", "start": 0.0, "end": 1.0, "speaker": "them"}
    live = SimpleNamespace(
        is_running=True, all_segments=lambda: [line],
        recent_segments=lambda last_seconds=0: [line])
    monkeypatch.setattr(type(app.svc.recording_svc), "live_transcriber", live)
    app.svc.recording_svc._session = session
    app.svc.recording_svc._recording = True
    app.svc.settings = app.svc.settings.saved_with(live_copilot_enabled=True)
    yield session
    app.svc.recording_svc._recording = False


def test_the_co_pilot_and_the_recap_know_it(app, call):
    from routers.recording import recording_recap
    asyncio.run(app._make_copilot_runner().tick())
    asyncio.run(recording_recap())
    asked = app.svc.live_summarizer.asked
    assert [name for name, _ in asked] == ["coach_tick", "live_recap"]
    assert all(FACT in text for _, text in asked)


def test_no_client_means_no_question_to_the_hub(app, call):
    call.client = ""
    asyncio.run(app._make_copilot_runner().tick())
    assert app.pulls == []
    assert FACT not in app.svc.live_summarizer.asked[0][1]


@pytest.mark.parametrize("route", ["prep_brief", "prep_brief_from_meeting"])
def test_a_brief_for_a_client_known_only_on_the_hub(app, route):
    from routers import prep_brief as briefs
    request = {
        "prep_brief": briefs.PrepBriefRequest,
        "prep_brief_from_meeting": briefs.PrepBriefFromMeetingRequest}[route]
    handler = getattr(briefs, route)
    asyncio.run(handler(request(subject="Kick-off", client="Acme")))
    [(_, text)] = app.svc.summarizer.asked
    assert FACT in text and "context_hub_data" in text

    asyncio.run(handler(request(subject="Kick-off", client="Globex")))
    assert len(app.svc.summarizer.asked) == 1, "there is nothing to brief from"
