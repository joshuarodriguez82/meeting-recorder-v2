"""
config.env holds the Anthropic, OpenAI-compatible and Hugging Face keys
in plain text (see the note in config/settings.py on why the plain copy
is kept alongside the keychain). On POSIX it must be readable by its
owner only, from the moment it exists, whatever the process umask is.

Windows has no mode bits to assert on: files under the user's profile
inherit an ACL limited to that user, and os.chmod there only toggles
the read-only flag. These tests are POSIX-only for that reason.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.modules.setdefault("dotenv", MagicMock())

from config import settings as settings_mod  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="POSIX mode bits; see module docstring")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture(params=[0o022, 0o000], ids=["umask022", "umask000"])
def umask(request):
    """The usual desktop umask, and a wide-open one: the file's mode
    must not depend on it."""
    old = os.umask(request.param)
    yield request.param
    os.umask(old)


def test_new_config_env_is_owner_only(tmp_path, umask):
    target = tmp_path / "MeetingRecorder" / "config.env"
    assert settings_mod.Settings._write_env_file(target, "KEY=value\n") is True
    assert target.read_text(encoding="utf-8") == "KEY=value\n"
    assert _mode(target) == 0o600


def test_rewriting_a_world_readable_config_env_tightens_it(tmp_path, umask):
    target = tmp_path / "config.env"
    target.write_text("OLD=1\n", encoding="utf-8")
    os.chmod(target, 0o644)
    assert settings_mod.Settings._write_env_file(target, "NEW=2\n") is True
    assert target.read_text(encoding="utf-8") == "NEW=2\n"
    assert _mode(target) == 0o600


def test_a_leftover_temp_file_does_not_lend_its_mode(tmp_path, umask):
    """The write goes through config.env.tmp and a rename. A temp file
    left behind by an interrupted save, created before this fix, is
    world-readable; opening it for writing keeps those bits unless they
    are reset."""
    target = tmp_path / "config.env"
    stale = tmp_path / "config.env.tmp"
    stale.write_text("half written", encoding="utf-8")
    os.chmod(stale, 0o644)
    assert settings_mod.Settings._write_env_file(target, "KEY=value\n") is True
    assert _mode(target) == 0o600
    assert not stale.exists()


def test_restrict_to_owner_tightens_an_existing_file(tmp_path):
    path = tmp_path / "config.env"
    path.write_text("KEY=value\n", encoding="utf-8")
    os.chmod(path, 0o664)  # nosec B103 - the permissive starting state under test
    settings_mod._restrict_to_owner(path)
    assert _mode(path) == 0o600


def test_restrict_to_owner_ignores_a_missing_file(tmp_path):
    settings_mod._restrict_to_owner(tmp_path / "absent.env")  # must not raise


def test_loading_settings_tightens_the_file_it_reads(tmp_path, monkeypatch):
    """An install from before this fix has a 0644 config.env and may
    never save settings again. Reading it is the one thing every launch
    does, so that is where the old file is tightened."""
    env_path = tmp_path / "config.env"
    env_path.write_text("WHISPER_MODEL=base\n", encoding="utf-8")
    os.chmod(env_path, 0o644)
    monkeypatch.setattr(settings_mod, "_resolve_env_path", lambda: env_path)
    monkeypatch.setattr(settings_mod, "dotenv_values", lambda _p: {})
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **kw: True)
    monkeypatch.setattr(settings_mod._secrets, "migrate_from_env", lambda _v: None)
    settings_mod.Settings.from_env()
    assert _mode(env_path) == 0o600
