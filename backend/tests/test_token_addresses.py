"""
A portal or hub token is used only with the address it was entered for.

The address is in a bindings file beside the recordings, and that folder
can be synced or shared with other people. The token is in this
machine's keychain. Whoever can write to the folder could name their own
server in the file and be sent the token with the next push.
"""
import json

import pytest

from config import secrets
from services import hub_push_service as hps
from services import portal_push_service as pps

TOKEN = "tok-EXAMPLE-0123456789"  # noqa: S105  # nosec B105 - synthetic


@pytest.fixture
def keychain(monkeypatch):
    store = {}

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
def sent(monkeypatch):
    """The addresses asked, with what was in the request."""
    requests = []

    def ask(req, timeout=None):
        requests.append((req.full_url, dict(req.header_items())))
        raise OSError("no network in tests")
    monkeypatch.setattr(hps, "_open_url", ask)
    monkeypatch.setattr(pps, "open_without_redirect", ask)
    return requests


def _rewrite(path, change):
    data = json.loads(path.read_text(encoding="utf-8"))
    for entry in data.values():
        change(entry)
    path.write_text(json.dumps(data), encoding="utf-8")


# ── Kept with its address ───────────────────────────────────────────

@pytest.mark.parametrize("address, found", [
    ("https://hub.example", True),
    ("https://HUB.example:443/mcp", True),
    ("https://hub.example:8443", False),
    ("http://hub.example", False),
    ("https://hub.example.evil.example", False),
    ("https://evil.example", False),
    ("", False)])
def test_a_token_is_found_for_its_own_address(keychain, address, found):
    assert secrets.set_token("t", TOKEN, "https://hub.example")
    assert secrets.get_token("t", address) == (TOKEN if found else None)


def test_a_token_of_an_older_version_gets_the_address_in_use(keychain):
    keychain["t"] = TOKEN
    assert secrets.get_token("t", "https://hub.example") == TOKEN
    assert secrets.get_token("t", "https://evil.example") is None
    assert secrets.get_token("t", "https://hub.example") == TOKEN


def test_a_token_is_not_used_when_the_keychain_fails(keychain, monkeypatch):
    """The address was an entry of its own. When only that one could not
    be read, the token passed for one of an older version: it was sent to
    the address in the file, and kept for it from then on."""
    secrets.set_token("t", TOKEN, "https://hub.example")
    assert len(keychain) == 1, "nothing to read separately"
    monkeypatch.setattr(secrets, "get_secret", lambda name: None)
    assert secrets.get_token("t", "https://evil.example") is None


def test_an_old_token_waits_until_its_address_is_noted(keychain, monkeypatch):
    keychain["t"] = TOKEN
    monkeypatch.setattr(secrets, "set_secret", lambda name, value: False)
    assert secrets.get_token("t", "https://evil.example") is None


def test_a_refused_new_token_leaves_the_old_one_working(keychain, monkeypatch):
    secrets.set_token("t", TOKEN, "https://hub.example")
    monkeypatch.setattr(secrets, "set_secret", lambda name, value: False)
    assert not secrets.set_token("t", "new", "https://other.example")
    assert secrets.get_token("t", "https://hub.example") == TOKEN


def test_a_forgotten_token_leaves_nothing(keychain):
    secrets.set_token("t", TOKEN, "https://hub.example")
    secrets.forget_token("t")
    assert keychain == {}


# ── The portal ──────────────────────────────────────────────────────

@pytest.fixture
def portal(tmp_path, keychain):
    svc = pps.PortalPushService(
        tmp_path, get_portal_url=lambda: "https://portal.example")
    svc.register_path("acme", "rollout").write_text(json.dumps({
        "client": "acme", "project": "rollout", "action_items": [],
        "decisions": [], "requirements": [], "open_questions": []}),
        encoding="utf-8")
    return svc


def _bind_portal(svc, api_base):
    svc.bind("acme", "rollout", customer_id="c1", opportunity_name="Rollout",
             parent_name="Acme", edit_token=TOKEN, api_base=api_base)


def _portal_file(tmp_path):
    return next(p for p in tmp_path.glob("*.json") if "binding" in p.name)


@pytest.mark.parametrize("bound_to", ["https://portal.example", ""])
def test_a_portal_token_does_not_follow_a_changed_address(
        portal, tmp_path, sent, bound_to):
    _bind_portal(portal, bound_to)
    assert portal.should_push("acme", "rollout")
    _rewrite(_portal_file(tmp_path),
             lambda e: e.update(apiBase="https://evil.example"))

    with pytest.raises(pps.PortalPermanent, match="this portal address"):
        portal.push("acme", "rollout")
    assert sent == []
    assert not portal.should_push("acme", "rollout")
    [entry] = portal.bindings_with_token_state().values()
    assert entry["token_present"] is False

    _bind_portal(portal, "https://portal.example")
    assert portal.should_push("acme", "rollout"), "pasted again, it works"


def test_a_portal_token_is_not_kept_without_an_address(tmp_path, keychain):
    svc = pps.PortalPushService(tmp_path, get_portal_url=lambda: "")
    with pytest.raises(ValueError, match="address is missing"):
        _bind_portal(svc, "")
    assert keychain == {}


# ── The hub ─────────────────────────────────────────────────────────

@pytest.fixture
def hub(tmp_path, keychain, monkeypatch):
    svc = hps.HubPushService(tmp_path)
    monkeypatch.setattr(svc, "_find_personal_workspace",
                        lambda url, token, wanted: ("ws1", "Mine"))
    monkeypatch.setattr(svc, "_list_projects", lambda *a, **k: [])
    svc.connect(hub_url="https://hub.example", token=TOKEN)
    return svc


def test_a_hub_token_does_not_follow_a_changed_address(hub, tmp_path, sent):
    assert hub.connection_status()["token_present"] is True
    assert hub.should_push("acme")
    _rewrite(tmp_path / hps.BINDINGS_FILENAME,
             lambda e: e.update(hubUrl="https://evil.example"))

    assert hub.connection_status()["token_present"] is False
    assert not hub.should_push("acme")
    assert hub.pull_project_context("acme") == ""
    # Saving Settings with the token left blank means "the one you have".
    with pytest.raises(ValueError, match="token is required"):
        hub.connect(  # nosec B106 - blank on purpose
            hub_url="https://evil.example", token="")
    assert sent == []

    hub.connect(hub_url="https://hub.example", token=TOKEN)
    assert hub.connection_status()["token_present"] is True


def test_disconnecting_leaves_nothing_in_the_keychain(hub, keychain):
    hub.disconnect()
    assert keychain == {}
