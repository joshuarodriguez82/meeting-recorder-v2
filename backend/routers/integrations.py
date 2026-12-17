"""
Browser extension and MCP integrations routes (/extension/*,
/integrations/mcp/*).
"""

import asyncio
from fastapi import HTTPException
from services.extension_bundle_service import extension_version_status
from services import mcp_bundle_service
from services import mcp_client_setup

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/extension/info")
async def extension_info():
    """Bundled vs. last-seen Chrome extension version, for the Settings
    Chrome Extension card. Never 500s: a dev checkout without a
    zip-bundle build (bundled_version None) and a store that has never
    seen a POST are both legitimate, reportable states, not errors."""
    bundled_extension_version = srv().bundled_extension_version
    extension_export_dir = srv().extension_export_dir
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    bundled = bundled_extension_version()
    last_seen_version = None
    last_seen_at = None
    if svc.extension_calendar_svc:
        try:
            status = await asyncio.to_thread(
                svc.extension_calendar_svc.capture_status)
            last_seen_version = status.get("last_seen_version")
            last_seen_at = status.get("last_seen_version_at")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Extension status unavailable: {e}")
    return {
        "bundled_version": bundled,
        "last_seen_version": last_seen_version,
        "last_seen_at": last_seen_at,
        "status": extension_version_status(bundled, last_seen_version, last_seen_at),
        "install_path": str(extension_export_dir()),
    }


@routes.post("/extension/install")
async def install_extension_files():
    """Write/refresh the bundled extension into its stable install
    folder (see extension_bundle_service.export_dir — NEVER changes
    between releases). A failure partway through never leaves a
    half-written folder presented as success; see export_extension_
    files's atomically-ish swap."""
    export_extension_files = srv().export_extension_files
    extension_export_dir = srv().extension_export_dir
    logger = srv().logger
    try:
        written = await asyncio.to_thread(export_extension_files)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("Extension export failed")
        raise HTTPException(status_code=500, detail=f"Export failed: {e}")
    return {
        "ok": True,
        "path": str(extension_export_dir()),
        "files": written,
        "file_count": len(written),
    }


@routes.get("/integrations/mcp/status")
async def mcp_status():
    """Can this machine launch the MCP server, and with which two paths?

    The Settings "AI assistant access" card renders entirely from this.
    Every field is answerable without the user knowing anything about
    their install, which is the point: before v2.72 the card asked them
    to paste `/absolute/path/to/mcp-server/.venv/bin/python`, a file
    that does not exist on a machine that installed the app instead of
    cloning the repo.

    Never 500s. `bundled: false` (this build carries no mcp-server/) is
    a state to report, not an error.
    """
    return await asyncio.to_thread(mcp_bundle_service.status)


@routes.post("/integrations/mcp/install")
async def mcp_install():
    """Install the MCP SDK into the app's own venv, on demand.

    On demand rather than at first launch deliberately — see
    mcp_bundle_service's module docstring: the bootstrap install is the
    one place where a resolution failure bricks the app before it
    starts, and this repo has shipped that bug. Here the worst case is
    a card that says pip failed, on a working app.

    A pip failure is reported as ok=false WITH pip's own output rather
    than raised as a 500: the reason (offline, blocked index, conflict)
    is in those lines and nowhere else.
    """
    result = await asyncio.to_thread(mcp_bundle_service.install_sdk)
    return {**result, "status": mcp_bundle_service.status()}


@routes.get("/integrations/mcp/clients")
async def mcp_clients():
    """Per-client setup state for the Settings card.

    Each AI tool keeps its own config in its own file. v2.72's card
    showed a Claude Code command and a Claude Desktop JSON block side by
    side without saying so, and a user who ran the command found Desktop
    still blind — `claude mcp add` writes ~/.claude.json, Desktop reads
    claude_desktop_config.json. This endpoint reports each client
    separately so the card can never imply that setting up one sets up
    another.

    `state` per client: manual (we don't write for it), absent, current,
    stale (configured, but pointing at paths that have moved), or
    unreadable.
    """
    status = await asyncio.to_thread(mcp_bundle_service.status)
    python, launcher = status.get("python") or "", status.get("launcher") or ""
    if not launcher:
        # Nothing to write yet — the MCP server isn't set up on this
        # machine. Say that rather than reporting every client "absent",
        # which reads as "press the button" for a button that can't work.
        return {"ready": False, "clients": []}
    clients = [
        await asyncio.to_thread(mcp_client_setup.client_status, cid, python, launcher)
        for cid in ("claude-desktop", "cursor", "claude-code", "vscode")
    ]
    return {"ready": True, "clients": clients}


@routes.post("/integrations/mcp/clients/{client_id}")
async def mcp_client_install(client_id: str):
    """Write our entry into one client's MCP config.

    Merges rather than replaces, backs the file up first, writes
    atomically, and refuses outright on a config it cannot parse — see
    mcp_client_setup's module docstring. Returns ok=false with a
    readable reason rather than raising, because every realistic failure
    here is something the user has to act on.
    """
    status = await asyncio.to_thread(mcp_bundle_service.status)
    if not status.get("ready"):
        raise HTTPException(
            status_code=409,
            detail="Turn on AI assistant access first — there is no server "
                   "to point the client at yet.")
    result = await asyncio.to_thread(
        mcp_client_setup.install, client_id,
        status.get("python") or "", status.get("launcher") or "")
    return result
