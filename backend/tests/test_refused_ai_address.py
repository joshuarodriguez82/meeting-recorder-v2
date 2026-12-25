"""
An AI address the app refuses to use must not send the text elsewhere.

Settings has two addresses: one for summaries, one for the Live
Co-Pilot, often a model on the user's own network. When the live one
could not be used, the live transcript went to the main provider instead,
which is the one thing its setting was there to prevent. And when the
main one could not be used, the app said an Anthropic key was missing.
"""

import asyncio
import os
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

from test_boot_smoke import isolated_server  # noqa: F401  (fixture)

# Plain http to a named computer: a transcript would cross the network
# unencrypted, so the client is not built.
REFUSED = "http://gpu-box:11434/v1"


class _Client:
    def __init__(self, **options):
        self.options = options


@pytest.fixture
def server(isolated_server, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(
        AsyncOpenAI=_Client,
        DefaultAsyncHttpxClient=lambda **k: SimpleNamespace(**k)))
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(
        AsyncAnthropic=_Client, Anthropic=_Client))
    monkeypatch.delitem(sys.modules, "core.summarizer", raising=False)
    monkeypatch.setattr(isolated_server, "Summarizer", None)

    import config.settings

    def load(**values):
        # Handed over as read: CI runs without python-dotenv, and other
        # tests put a stand-in in its place.
        (tmp_path / "config.env").touch()
        monkeypatch.setattr(
            config.settings, "dotenv_values",
            lambda path, **_: dict(values))
        monkeypatch.setattr(
            config.settings, "load_dotenv", lambda *a, **k: True)
        services = isolated_server.Services()
        services.load_settings()
        monkeypatch.setattr(isolated_server, "svc", services)
        return services

    monkeypatch.setattr(isolated_server, "load", load, raising=False)
    with mock.patch.dict(os.environ):
        for name in [n for n in os.environ if "API_KEY" in n or "LIVE_" in n]:
            del os.environ[name]
        yield isolated_server
    sys.modules.pop("core.summarizer", None)


MAIN = {"AI_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-ant-placeholder"}
LIVE = {"LIVE_AI_PROVIDER": "openai", "LIVE_CLAUDE_MODEL": "llama3"}


def test_live_calls_do_not_move_to_the_main_provider(server):
    services = server.load(**MAIN, **LIVE, LIVE_OPENAI_BASE_URL=REFUSED)

    assert services.summarizer is not None
    assert services.live_summarizer is None
    assert "Base URL" in services.no_ai(live=True)
    assert "Anthropic" not in services.no_ai(live=True)


@pytest.mark.parametrize("live", [
    {}, {**LIVE, "LIVE_OPENAI_BASE_URL": "http://localhost:11434/v1"}])
def test_an_address_that_can_be_used_still_is(server, live):
    services = server.load(**MAIN, **live)
    assert services.live_summarizer is not None
    assert (services.live_summarizer is services.summarizer) == (not live)
    assert services.live_ai_problem == ""


def _on_a_call(server, monkeypatch, services):
    transcriber = SimpleNamespace(
        is_running=True,
        all_segments=lambda: [{"text": "Hello."}],
        recent_segments=lambda last_seconds: [{"text": "Hello."}])
    monkeypatch.setattr(services, "recording_svc", SimpleNamespace(
        is_recording=True, live_transcriber=transcriber,
        current_session=SimpleNamespace(
            notes="", client="", project="", copilot_qa=[])))


def test_nothing_live_is_sent_and_the_reason_is_given(server, monkeypatch):
    from fastapi.testclient import TestClient
    services = server.load(**MAIN, **LIVE, LIVE_OPENAI_BASE_URL=REFUSED,
                           LIVE_COPILOT_ENABLED="true")

    def sent(*a, **k):
        raise AssertionError("the main provider was asked")
    for name in ("answer_question", "live_recap", "coach_tick"):
        monkeypatch.setattr(type(services.summarizer), name, sent)
    _on_a_call(server, monkeypatch, services)

    assert server._copilot_deps() is None, "no coaching ticks either"
    client = TestClient(server.app, raise_server_exceptions=False)
    for path, body in (("/recording/copilot/ask", {"question": "When?"}),
                       ("/recording/recap", None)):
        reply = client.post(path, json=body)
        assert reply.status_code == 503, (path, reply.text)
        assert "Base URL" in reply.text, path
    reply = client.post("/diagnostics/llm-test", json={"scope": "live"})
    assert reply.json()["ok"] is False
    assert "Base URL" in reply.json()["error"]


def test_a_refused_main_address_is_named(server):
    services = server.load(AI_PROVIDER="openai", OPENAI_API_KEY="placeholder",
                           OPENAI_BASE_URL=REFUSED)
    assert services.summarizer is None
    assert "Base URL" in services.no_ai()
    assert "Base URL" in services.no_ai(live=True)


def test_with_nothing_set_up_it_says_so(server):
    services = server.load()
    assert services.no_ai().startswith("No AI provider is set up.")


def test_processing_keeps_the_transcript_and_says_why(server, monkeypatch):
    """The transcript is made on this machine. What failed is the part
    after it, and that is what the run has to report."""
    from fastapi import HTTPException
    from models.session import Session
    from models.segment import Segment
    services = server.load(AI_PROVIDER="openai", OPENAI_API_KEY="placeholder",
                           OPENAI_BASE_URL=REFUSED,
                           HF_TOKEN="hf_placeholder")  # nosec B106 - placeholder
    session = Session("AAAA1111")
    session.segments = [Segment("SPEAKER_00", 0.0, 2.0, "Hello.")]
    services.session_svc.save(session)
    queued = []
    monkeypatch.setattr(server, "_export_after_processing", queued.append)

    with pytest.raises(HTTPException) as failed:
        asyncio.run(server.process_full(
            "AAAA1111", server.ProcessFullRequest()))

    assert "Base URL" in failed.value.detail
    assert services.session_svc.load("AAAA1111")["segments"]
    assert queued == ["AAAA1111"]
