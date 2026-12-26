"""The Live Co-Pilot's own AI provider, with and without a main one."""
import pytest

from test_boot_smoke import isolated_server  # noqa: F401

LOCAL = {"live_ai_provider": "openai",
         "live_openai_base_url": "http://127.0.0.1:11434/v1"}


@pytest.fixture
def services(isolated_server, monkeypatch):  # noqa: F811
    server = isolated_server

    class _AI:
        def __init__(self, **kw):
            if kw.get("base_url") == "http://named-host/v1":
                raise ValueError("The address was refused.")
            self.kw = kw
    monkeypatch.setattr(server, "Summarizer", _AI)
    base = server.Settings.from_env()

    def load(**fields):
        monkeypatch.setattr(server.Settings, "from_env", classmethod(
            lambda cls: base.saved_with(**fields)))
        monkeypatch.setattr(server, "svc", server.Services())
        server.svc.load_settings()
        return server.svc
    load.server = server
    return load


def test_a_local_model_coaches_without_a_main_provider(services):
    svc = services(**LOCAL, live_claude_model="llama3")
    assert svc.summarizer is None
    assert svc.live_summarizer.kw["model"] == "llama3"
    assert services.server._briefing_ai() is svc.live_summarizer


def test_a_claude_model_is_not_asked_of_another_hosted_provider(services):
    main = {"live_claude_model": "", "ai_provider": "anthropic",
            "anthropic_api_key": "k", "claude_model": "claude-x"}
    svc = services(**LOCAL, **main)
    assert svc.live_summarizer.kw["model"] == "claude-x", (
        "a local server with one model answers to any name")
    svc = services(live_ai_provider="openai", live_openai_api_key="k",
                   live_openai_base_url="https://api.example.com/v1", **main)
    assert svc.live_summarizer is None, "and the main one is not used instead"
    assert "No model is chosen" in svc.no_ai(live=True)
    svc = services(live_ai_provider="anthropic", live_claude_model="",
                   ai_provider="anthropic", anthropic_api_key="k",
                   claude_model="claude-x")
    assert svc.live_summarizer.kw["model"] == "claude-x"


def test_a_refused_main_provider_is_not_replaced_by_the_live_one(services):
    svc = services(**LOCAL, live_claude_model="llama3", ai_provider="openai",
                   openai_base_url="http://named-host/v1")
    assert svc.live_summarizer is not None
    assert services.server._briefing_ai() is None
    assert "refused" in svc.no_ai()
