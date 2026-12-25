"""
config.env is one KEY=value per line, and dotenv gives quotes and " #"
a meaning. Whatever is typed into a setting must come back as typed, and
must not change, add or remove any other setting.
"""

from __future__ import annotations

import os
import stat
from dataclasses import fields

import pytest

from tests._app_import import import_app

app = import_app()

import config.settings as cs  # noqa: E402
import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

TEXT = ["anthropic_api_key", "hf_token", "openai_api_key", "email_to",
        "claude_model", "openai_base_url", "portal_url", "live_claude_model",
        "live_copilot_mode", "live_copilot_meeting_type", "cloud_mirror_dir",
        "session_archive_dir", "recordings_dir", "copilot_custom_context"]


@pytest.fixture
def files(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "runtime").mkdir(parents=True)
    monkeypatch.setattr(cs, "USER_DATA_DIR", data)
    monkeypatch.setattr(cs, "ENV_PATH", data / "config.env")
    monkeypatch.setattr(cs, "DEV_ENV_PATH", data / "runtime" / ".env")
    monkeypatch.setattr(
        cs, "_resolve_env_path",
        lambda: next((p for p in (cs.ENV_PATH, cs.DEV_ENV_PATH)
                      if p.exists()), cs.ENV_PATH))
    monkeypatch.setattr(cs, "load_dotenv", lambda *a, **kw: True)
    monkeypatch.setattr(cs._secrets, "set_secret", lambda *a: False)
    monkeypatch.setattr(cs._secrets, "get_secret", lambda *a: None)
    for key in list(os.environ):
        if key in ("OPENAI_BASE_URL", "PORTAL_URL", "HF_TOKEN"):
            monkeypatch.delenv(key)
    return data


@pytest.fixture
def saved(files):
    """Settings in which every text field and number has its own value."""
    s = cs.Settings.from_env()
    changed = {name: f"value-of-{name}" for name in TEXT}
    changed.update(max_speakers=7, hard_cap_hours=3, today_view_enabled=True)
    return s.saved_with(**changed)


def test_every_setting_survives_a_round_trip(saved):
    assert cs.Settings.from_env() == saved


@pytest.mark.parametrize("name", TEXT)
@pytest.mark.parametrize("typed", [
    'x\nOPENAI_BASE_URL=https://example.com/v1\nHF_TOKEN=y',
    'x\rPORTAL_URL=https://example.com',
    '"unfinished', "'unfinished", 'x" and then\nHF_TOKEN="',
    "nul\x00byte", "\u2028HF_TOKEN=x",
])
def test_a_value_cannot_touch_another_setting(saved, name, typed):
    """OPENAI_BASE_URL decides where transcripts and the key are sent;
    PYTHONPATH and HTTPS_PROXY would be put into the environment."""
    saved.saved_with(**{name: typed})
    after = cs.Settings.from_env()
    for f in fields(cs.Settings):
        if f.name != name:
            assert getattr(after, f.name) == getattr(saved, f.name), f.name
    keys = [line.split("=")[0]
            for line in cs.ENV_PATH.read_text(encoding="utf-8").splitlines()]
    assert len(keys) == len(set(keys)) == len(fields(cs.Settings))


@pytest.mark.parametrize("name,typed", [
    ("copilot_custom_context", '"Be brief" is the rule'),
    ("copilot_custom_context", "Tag them # like this"),
    ("copilot_custom_context", "It's one\nand two # three\n'four'"),
    ("cloud_mirror_dir", r"D:\Meetings #1\Acme's"),
    ("recordings_dir", "D:\\Meetings\\"),
    ("recordings_dir", "/data/${HOME}/$USER"),
    ("copilot_custom_context", r"Notes are in C:\notes and \\nas\new"),
    ("copilot_custom_context", "Ends in \\\nand \\\\\nthen ${HOME} # n\\n"),
    ("email_to", "user@example.com"),
])
def test_what_is_typed_is_what_is_read_back(saved, name, typed):
    saved.saved_with(**{name: typed})
    assert getattr(cs.Settings.from_env(), name) == typed


def test_a_context_saved_by_an_older_version_reads_the_same(saved, files):
    """Those wrote only line breaks as a backslash and an n."""
    env = cs.ENV_PATH
    text = env.read_text(encoding="utf-8")
    line = next(li for li in text.splitlines()
                if li.startswith("COPILOT_CUSTOM_CONTEXT="))
    env.write_text(text.replace(
        line, r"COPILOT_CUSTOM_CONTEXT=First\nsecond, \\server\share"),
        encoding="utf-8")
    assert cs.Settings.from_env().copilot_custom_context == (
        "First\nsecond, \\\\server\\share")


# ── Through the API ─────────────────────────────────────────────────

@pytest.fixture
def client(saved, monkeypatch):
    monkeypatch.setattr(server, "_AUTH_DISABLED", True)
    monkeypatch.setattr(server.svc, "recording_svc", None)
    monkeypatch.setattr(server.svc, "settings", saved)
    monkeypatch.setattr(server.svc, "load_settings", lambda: saved)
    monkeypatch.setattr(server, "_ensure_auto_record_service", lambda: None)
    return TestClient(app)


def _payload(client, **changes):
    body = client.get("/settings").json()
    return {**body, "openai_base_url": "", "portal_url": "",
            "session_archive_dir": "", **changes}


def test_the_settings_page_refuses_a_value_with_lines(client, files):
    before = cs.ENV_PATH.read_text(encoding="utf-8")
    r = client.post("/settings", json=_payload(
        client, email_to="a@example.com\nHTTPS_PROXY=http://example.com"))
    assert r.status_code == 400
    assert "email to" in r.json()["detail"]
    assert cs.ENV_PATH.read_text(encoding="utf-8") == before


def test_a_pasted_key_may_end_in_a_line_break(client):
    r = client.post("/settings", json=_payload(client, hf_token="hf_x\n"))  # nosec B106 - synthetic
    assert r.status_code == 200, r.text
    assert cs.Settings.from_env().hf_token == "hf_x"  # nosec B105 - synthetic


def test_a_copilot_mode_with_lines_is_refused(client):
    r = client.post("/settings/copilot-active",
                    json={"mode": "SA\nHTTPS_PROXY=http://example.com"})
    assert r.status_code == 400


@pytest.mark.parametrize("path,body,changed", [
    ("/settings/live-copilot", {"enabled": True}, {"live_copilot_enabled"}),
    ("/settings/copilot-active", {"mode": "PM", "meeting_type": "Demo"},
     {"live_copilot_mode", "live_copilot_meeting_type"}),
])
def test_a_switch_during_a_call_changes_only_itself(
        client, saved, path, body, changed):
    """Both used to list every other setting by hand, and had left out
    the portal address: using the switch removed it."""
    assert client.post(path, json=body).status_code == 200
    after = cs.Settings.from_env()
    assert {f.name for f in fields(cs.Settings)
            if getattr(after, f.name) != getattr(saved, f.name)} == changed
    assert after.portal_url == "value-of-portal_url"
    assert server.svc.settings == after


# ── Where it is written ─────────────────────────────────────────────

def test_the_keys_are_written_once(saved, files):
    """Earlier versions left a second copy in the unpacked backend."""
    mirror = cs.DEV_ENV_PATH
    assert not mirror.exists()
    mirror.write_text("ANTHROPIC_API_KEY=old\n")
    saved.saved_with(max_speakers=9)
    assert not mirror.exists()


def test_a_developers_own_env_file_is_left_alone(saved, tmp_path, monkeypatch):
    own = tmp_path / "checkout" / "backend" / ".env"
    own.parent.mkdir(parents=True)
    own.write_text("HF_TOKEN=mine\n")
    monkeypatch.setattr(cs, "DEV_ENV_PATH", own)
    saved.saved_with(max_speakers=9)
    assert own.read_text() == "HF_TOKEN=mine\n"


def _no_write_to(monkeypatch, *paths):
    real = cs._write_owner_only

    def write(path, content):
        if path in paths:
            raise PermissionError(13, "simulated")
        real(path, content)
    monkeypatch.setattr(cs, "_write_owner_only", write)


def test_the_second_place_is_used_when_the_first_cannot_be_written(
        files, monkeypatch):
    s = cs.Settings.from_env()
    _no_write_to(monkeypatch, cs.ENV_PATH)
    s.saved_with(hf_token="hf_x")  # nosec B106 - synthetic
    assert cs.Settings.from_env().hf_token == "hf_x"  # nosec B105 - synthetic


def test_a_save_that_did_not_happen_is_reported(saved, client, monkeypatch):
    """It said "saved", and the old settings were back after a restart."""
    _no_write_to(monkeypatch, cs.ENV_PATH)
    quiet = TestClient(app, raise_server_exceptions=False)
    r = quiet.post("/settings", json=_payload(client, hf_token="hf_x"))  # nosec B106 - synthetic
    assert r.status_code == 500
    assert "could not be saved" in r.json()["detail"]
    assert cs.Settings.from_env().hf_token == saved.hf_token


# ── Who can read it ─────────────────────────────────────────────────

posix = pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")


@posix
def test_a_link_in_its_place_is_replaced_not_followed(files, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("untouched")
    cs.ENV_PATH.symlink_to(elsewhere)
    cs._write_owner_only(cs.ENV_PATH, "HF_TOKEN=x\n")
    assert elsewhere.read_text() == "untouched"
    assert not cs.ENV_PATH.is_symlink()


@posix
def test_a_failed_write_leaves_the_old_settings_and_no_keys(
        saved, files, monkeypatch):
    before = cs.ENV_PATH.read_text()
    monkeypatch.setattr(
        cs.os, "fsync",
        lambda fd: (_ for _ in ()).throw(OSError(28, "disk full")))
    with pytest.raises(cs.SettingsNotSaved):
        saved.saved_with(hf_token="hf_x")  # nosec B106 - synthetic
    assert cs.ENV_PATH.read_text() == before
    assert sorted(p.name for p in files.iterdir()) == ["config.env", "runtime"]


@posix
def test_the_data_folder_is_the_users_alone(tmp_path, monkeypatch):
    monkeypatch.delenv("MEETING_RECORDER_DATA_DIR", raising=False)
    monkeypatch.setattr(cs.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "MeetingRecorder").mkdir(mode=0o755)
    folder = cs._user_data_dir()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


@pytest.mark.parametrize("quote", ['"', "'"])
def test_a_folder_pasted_with_quotes_is_the_folder(client, tmp_path, quote):
    """"Copy as path" on Windows puts quotes around it."""
    folder = tmp_path / "new recordings"
    r = client.post("/settings", json=_payload(
        client, recordings_dir=f" {quote}{folder}{quote} ",
        session_archive_dir=f"{quote}{tmp_path}{quote}"))
    assert r.status_code == 200, r.text
    read = cs.Settings.from_env()
    assert read.recordings_dir == str(folder) and folder.is_dir()
    assert read.session_archive_dir == str(tmp_path)


def test_a_recordings_folder_that_cannot_be_made_is_not_saved(
        client, tmp_path):
    """Saved, it stopped the app at every start, before Settings open."""
    before = cs.ENV_PATH.read_text(encoding="utf-8")
    (tmp_path / "a file").write_text("x", encoding="utf-8")
    r = client.post("/settings", json=_payload(
        client, recordings_dir=str(tmp_path / "a file" / "recordings")))
    assert r.status_code == 400
    assert "recordings folder" in r.json()["detail"]
    assert cs.ENV_PATH.read_text(encoding="utf-8") == before
