"""
OS-keychain credential storage for the sensitive settings:
ANTHROPIC_API_KEY, HF_TOKEN, OPENAI_API_KEY, LIVE_ANTHROPIC_API_KEY,
LIVE_OPENAI_API_KEY.

Backend per platform (auto-detected by the `keyring` package):
  Windows: Windows Credential Manager
  macOS:   Keychain
  Linux:   Secret Service (GNOME Keyring / KWallet) — best-effort

If `keyring` is unavailable or its backend is broken (locked keychain,
headless Linux without a daemon), every helper falls back to a no-op
that leaves the value in config.env. The settings layer stays functional
in that case — security degrades, app does not.

First-time migration: when get_secret(name) is called and the keychain
has no entry but the legacy config.env has a non-empty value, the value
is copied into the keychain and BLANKED from the file on the next save.
This is a one-shot migration; subsequent reads come from the keychain.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from utils.endpoint_guard import same_origin

log = logging.getLogger(__name__)

SERVICE_NAME = "MeetingRecorder"
SECRET_KEYS = (
    "ANTHROPIC_API_KEY",
    "HF_TOKEN",
    "OPENAI_API_KEY",
    "LIVE_ANTHROPIC_API_KEY",
    "LIVE_OPENAI_API_KEY",
)

try:
    import keyring  # type: ignore
    import keyring.errors  # type: ignore
    _KEYRING_OK = True
except Exception as e:  # pragma: no cover — missing dep / broken backend
    keyring = None  # type: ignore
    _KEYRING_OK = False
    log.info("keyring unavailable, falling back to config.env: %s", e)


def available() -> bool:
    """True if the OS keychain is usable on this machine."""
    return _KEYRING_OK


def get_secret(name: str) -> Optional[str]:
    """Read a secret from the keychain. Returns None on miss or failure."""
    if not _KEYRING_OK:
        return None
    try:
        return keyring.get_password(SERVICE_NAME, name)
    except Exception as e:
        log.warning("keyring read failed for %s: %s", name, e)
        return None


def set_secret(name: str, value: str) -> bool:
    """
    Write a secret to the keychain. Empty value means delete.
    Returns True if the keychain accepted the write.
    """
    if not _KEYRING_OK:
        return False
    try:
        if value:
            keyring.set_password(SERVICE_NAME, name, value)
        else:
            try:
                keyring.delete_password(SERVICE_NAME, name)
            except keyring.errors.PasswordDeleteError:
                pass  # already absent
        return True
    except Exception as e:
        log.warning("keyring write failed for %s: %s", name, e)
        return False


def set_token(name: str, token: str, address: str) -> bool:
    """Keep ``token`` for use with ``address`` and no other. False when
    the keychain did not take it."""
    return set_secret(name, json.dumps({"address": address, "token": token}))


def forget_token(name: str) -> None:
    set_secret(name, "")


def get_token(name: str, address: str) -> Optional[str]:
    """The token kept under ``name``, or None when there is none for
    ``address``.

    Which address a hub binding uses is in a file beside the
    recordings, and that folder can be synced or shared. Someone else who
    can write to it could name their own server there and be sent the
    token. So the address is kept with the token, in one entry: with two,
    the token was still found when reading its address failed. A binding
    with another address needs its token entered again.

    A token from a version that kept no address is good for the one its
    binding has when it is first read here, once that has been noted."""
    entry = get_secret(name)
    if not entry or not address:
        return None
    try:
        kept = json.loads(entry)
    except ValueError:
        kept = None
    if not isinstance(kept, dict):
        return entry if set_token(name, entry, address) else None
    if same_origin(str(kept.get("address") or ""), address):
        return kept.get("token") or None
    log.warning("What is saved under %s was entered for another address than the "
                "one its binding has now; not using it", name)
    return None


def forget_portal_tokens(folder: Path) -> None:
    """Remove the edit tokens of the SA Tools Portal, which the app no
    longer talks to.

    They are named after the entries of portal_bindings.json. The file stays:
    no token is in it, and another computer that shares the folder finds
    its own tokens by it."""
    try:
        bindings = json.loads(
            (folder / "portal_bindings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for scope in bindings if isinstance(bindings, dict) else ():
        forget_token(f"portal_edit_token::{scope}")


def migrate_from_env(env_values: dict) -> dict:
    """
    One-shot migration: for each secret key in env_values that has a
    non-empty value AND no keychain entry yet, copy it into the keychain.
    Returns a dict of {key: True} for keys that were successfully migrated
    (caller should blank these in config.env on the next save). Migration
    failures are silent — caller keeps the env value as a fallback.
    """
    migrated: dict = {}
    if not _KEYRING_OK:
        return migrated
    for k in SECRET_KEYS:
        v = (env_values.get(k) or "").strip()
        if not v:
            continue
        if get_secret(k):
            continue  # keychain already has it
        if set_secret(k, v):
            migrated[k] = True
            log.info("migrated %s into OS keychain", k)
    return migrated
