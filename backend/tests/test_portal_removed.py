"""The SA Tools Portal link is gone, and leaves no credential behind.

Up to 2.92 each bound project had an edit token in the OS keychain, named
after its entry in portal_bindings.json beside the recordings. Nothing
reads those tokens now, so they are removed.
"""
import json
import threading

import pytest
from fastapi.testclient import TestClient

from config import secrets
from config import settings as cs
from models.session import Session
from test_boot_smoke import isolated_server  # noqa: F401

FILE = "portal_bindings.json"


@pytest.fixture
def keychain(monkeypatch):
    store = {
        "portal_edit_token::acme__rollout": "synthetic-1",
        "portal_edit_token::globex__phase_1": "synthetic-2",
        "context_hub_token::@connection": "synthetic-3",
        "ANTHROPIC_API_KEY": "synthetic-4",
    }

    def set_secret(name, value):
        if value:
            store[name] = value
        else:
            store.pop(name, None)
        return True
    monkeypatch.setattr(secrets, "set_secret", set_secret)
    monkeypatch.setattr(secrets, "get_secret", store.get)
    return store


@pytest.fixture
def app(isolated_server, monkeypatch):  # noqa: F811
    """The real app, with its data in a temporary folder."""
    server = isolated_server
    monkeypatch.setattr(server, "svc", server.Services())
    monkeypatch.setattr(server, "_ensure_auto_record_service", lambda: None)
    return server


def _others(store):
    return sorted(store) == ["ANTHROPIC_API_KEY", "context_hub_token::@connection"]


def test_the_edit_tokens_are_removed_and_nothing_else(tmp_path, keychain):
    text = json.dumps({"acme__rollout": {"client": "acme"},
                       "globex__phase_1": {"client": "globex"}})
    (tmp_path / FILE).write_text(text, encoding="utf-8")
    secrets.forget_portal_tokens(tmp_path)
    assert _others(keychain)
    # Another computer that shares the folder finds its tokens by it.
    assert (tmp_path / FILE).read_text(encoding="utf-8") == text
    secrets.forget_portal_tokens(tmp_path)
    assert _others(keychain)


@pytest.mark.parametrize("content", [None, b"", b"not json", b"[1]", b"\xff\xfe"])
def test_a_missing_or_damaged_file_changes_nothing(tmp_path, keychain, content):
    if content is not None:
        (tmp_path / FILE).write_bytes(content)
    before = dict(keychain)
    secrets.forget_portal_tokens(tmp_path)
    assert keychain == before


def test_it_happens_once_when_the_app_starts(app, monkeypatch):
    folders, called = [], threading.Event()

    def note(folder):
        folders.append(str(folder))
        called.set()
    monkeypatch.setattr(secrets, "forget_portal_tokens", note)
    app.svc.load_settings()
    assert called.wait(10)
    app.svc.reload_settings()
    assert folders == [app.svc.settings.recordings_dir]


def test_no_address_or_setting_of_the_portal_is_left(app):
    assert not [r.path for r in app.app.routes
                if getattr(r, "path", "").startswith("/portal")]
    assert not hasattr(cs.Settings.from_env(), "portal_url")
    assert "portal_url" not in app.SettingsDTO.model_fields


def test_settings_from_a_page_that_still_sends_the_address(app, monkeypatch):
    """Such a page can be open while the app is updated."""
    monkeypatch.setattr(app, "_AUTH_DISABLED", True)
    app.svc.load_settings()
    client = TestClient(app.app)
    body = {**client.get("/settings").json(),
            "portal_url": "https://portal.example.com"}
    r = client.post("/settings", json=body)
    assert r.status_code == 200, r.text
    assert "PORTAL_URL" not in cs.ENV_PATH.read_text(encoding="utf-8")


def test_reading_the_register_writes_no_file(app):
    """It was written for the portal push alone, with what was said in the
    meetings, into a folder that can be shared."""
    app.svc.load_settings()
    meeting = Session(session_id="session_20260820_101500")
    meeting.client, meeting.project = "Acme", "Rollout"
    app.svc.session_svc.save(meeting)
    register = app.svc.engagement_svc.build_register("Acme", "Rollout")
    assert register["session_count"] == 1
    assert not list(app.svc.session_svc.recordings_dir.glob("engagement_*"))
