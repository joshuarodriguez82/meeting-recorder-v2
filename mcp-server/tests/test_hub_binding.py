"""Tests for get_context_hub_binding MCP tool and formatting."""

from __future__ import annotations

import re

import httpx
import pytest

from meeting_recorder_mcp import server as mcp_server
from meeting_recorder_mcp.client import MeetingRecorderClient
from meeting_recorder_mcp.discovery import BackendLocation
from meeting_recorder_mcp.formatting import render_hub_binding
from tests import stub_backend
from tests.conftest import make_client

# Copied from HubPushService.bindings_with_token_state() output shape.
SAMPLE_BINDINGS = {
    "acme__contact_center": {
        "client": "acme",
        "project": "contact center",
        "hubUrl": "https://hub.example.com",
        "workspaceId": "ws-personal",
        "projectId": "P-10",
        "workspaceName": "My workspace",
        "projectName": "Acme Contact Center",
        "boundAt": "2026-12-16T18:00:00+00:00",
        "enabled": True,
        "broken": False,
        "broken_reason": "",
        "last_push_at": None,
        "last_push_result": None,
        "pushed_sessions": [],
        "token_present": True,
    }
}


def test_render_hub_binding_bound_and_unbound():
    out = render_hub_binding(SAMPLE_BINDINGS, "Acme", "Contact Center")
    assert "workspaceId: ws-personal" in out
    assert "projectId: P-10" in out
    assert "tokenPresent: True" in out

    missing = render_hub_binding(SAMPLE_BINDINGS, "Globex")
    assert "NOT BOUND" in missing


@pytest.mark.asyncio
async def test_get_context_hub_binding_tool_over_mock_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hub/bindings":
            return httpx.Response(200, json=SAMPLE_BINDINGS)
        return httpx.Response(404, json={"detail": "not found"})

    transport = httpx.MockTransport(handler)
    client = MeetingRecorderClient(
        location=BackendLocation(
            base_url="http://127.0.0.1:8765",
            token="a" * 64,
            token_source="test",
            token_looks_unusual=False,
        ),
        transport=transport,
    )
    prev = mcp_server._client_factory
    mcp_server.set_client_factory(lambda: client)
    try:
        out = await mcp_server.get_context_hub_binding("Acme", "Contact Center")
        assert "ws-personal" in out
        assert "P-10" in out
    finally:
        mcp_server.set_client_factory(prev)


# HubPushService.bindings_with_token_state() for the Settings connection.
SAMPLE_CONNECTION = {
    "@connection": {
        "hubUrl": "https://hub.example.com",
        "workspaceId": "aaaaaaaaa2",
        "workspaceName": "My workspace",
        "workspaceKind": "personal",
        "connectedAt": "2026-12-20T18:00:00+00:00",
        "enabled": True,
        "broken": False,
        "broken_reason": "",
        "last_push_at": None,
        "last_push_result": None,
        "pushed_sessions": ["S1"],
        "clientProjects": {"acme": {"projectId": "P-41", "projectName": "Acme"}},
        "token_present": True,
        "pushed_count": 1,
    }
}


def test_render_hub_binding_through_the_settings_connection():
    out = render_hub_binding(SAMPLE_CONNECTION, "Acme", "Contact Center")
    assert "workspaceId: aaaaaaaaa2" in out
    assert "projectId: P-41" in out
    assert "tokenPresent: True" in out

    fresh = render_hub_binding(SAMPLE_CONNECTION, "Globex")
    assert "created on the client's first pushed meeting" in fresh


def test_a_client_of_several_words_finds_its_hub_project():
    out = render_hub_binding(stub_backend.HUB_BINDINGS, "Zorg  & Co.")
    assert "projectId: P-42" in out


def test_what_is_switched_off_or_not_asked_for_is_said():
    off = {"@connection": {
        **stub_backend.HUB_BINDINGS["@connection"], "enabled": False}}
    assert "switched off" in render_hub_binding(off, "ACME")
    scoped = {k: {**v, "enabled": False} for k, v in SAMPLE_BINDINGS.items()}
    assert "switched off" in render_hub_binding(scoped, "Acme")
    assert "client is needed" in render_hub_binding(SAMPLE_CONNECTION, " ")


async def test_meetings_are_found_however_the_client_is_written():
    mcp_server.set_client_factory(lambda: make_client())
    try:
        assert "ACME — Discovery Call" in await mcp_server.list_meetings(
            client="acme")
    finally:
        mcp_server.set_client_factory(mcp_server.MeetingRecorderClient)


@pytest.mark.parametrize("client, project", [
    ("ACME", "CCaaS Migration"),
    ("Globex Corp!", "Genesys  Migration"),
    ("Zorg & Co.", "Phase 1 — Discovery"),
    ("A!", "B"),
    ("A", "!B"),
    ("Müller", ""),
])
def test_a_binding_is_found_under_the_backends_key(client, project):
    """This package can't import the backend, so the rule for the key is in
    both. Here it is worked out as scope_key() in
    backend/services/hub_push_service.py does: joined first, then slugged."""
    raw = "__".join(p.strip().lower() for p in (client, project) if p.strip())
    key = re.sub(r"[^A-Za-z0-9._-]+", "_", raw)
    entry = {**SAMPLE_BINDINGS["acme__contact_center"], "projectId": "P-77"}
    assert "projectId: P-77" in render_hub_binding({key: entry}, client, project)
