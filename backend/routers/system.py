"""
System route: open a folder in the OS file manager
(/system/open-folder).
"""

import os
import re
import subprocess  # nosec B404 - fixed-argv folder openers only
import sys
from pathlib import Path
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class OpenFolderRequest(BaseModel):
    # Keys: "recordings" opens the configured recordings dir, "client"
    # opens the designated folder for a client, or explicit "path".
    kind: str = "recordings"
    client: Optional[str] = None
    path: Optional[str] = None


@routes.post("/system/open-folder")
async def open_folder(req: OpenFolderRequest):
    """
    Opens a folder in Windows Explorer. Uses os.startfile (ShellExecute
    under the hood) so there's no console flash — unlike the old
    powershell-spawning shortcut path.
    """
    _resolve_within_app_data_dir = srv()._resolve_within_app_data_dir
    _resolve_within_client_export_folders = srv()._resolve_within_client_export_folders
    _resolve_within_scan_roots = srv()._resolve_within_scan_roots
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    target: Optional[str] = None
    if req.kind == "recordings":
        target = svc.settings.recordings_dir
    elif req.kind == "client":
        if not req.client:
            raise HTTPException(status_code=400, detail="client required")
        cfg = svc.client_cfg_svc.get(req.client)
        if not cfg or not cfg.export_folder:
            raise HTTPException(
                status_code=404,
                detail=f"No designated folder set for '{req.client}'")
        target = cfg.export_folder
    elif req.kind == "path":
        target = req.path
    if not target:
        raise HTTPException(status_code=400, detail="path required")
    p = Path(target)
    if req.kind == "path":
        # An arbitrary caller-supplied path used to be opened as-is —
        # and CREATED if missing, an "open folder" call that wrote to
        # any location the request named. os.startfile is ShellExecute:
        # pointed at a file, it runs the handler. The only real caller
        # (the "show in folder" button for a backend-produced export)
        # only ever needs paths inside the app's own roots, so contain
        # to those plus configured client export folders — the same
        # posture as the audio/screenshot endpoints.
        resolved = _resolve_within_scan_roots(target)
        if resolved is None:
            resolved = _resolve_within_app_data_dir(target)
        if resolved is None:
            resolved = _resolve_within_client_export_folders(target)
        if resolved is None:
            logger.warning(
                "open-folder: refusing path outside recordings/archive/"
                "app-data/client-export roots: %r", target)
            raise HTTPException(
                status_code=400,
                detail="Path is outside the app's folders")
        if not resolved.exists():
            # Opening must never create. A missing-but-contained path
            # means the export it came from is gone — say so.
            raise HTTPException(status_code=404,
                                detail="Folder no longer exists")
        p = resolved
    else:
        # Settings name these, and the clients' file can be synced.
        p = p.expanduser().absolute()
    if req.kind != "path" and not p.exists():
        # recordings/client dirs are app-owned; creating them on first
        # open is the fresh-install behavior the UI depends on.
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise HTTPException(status_code=400, detail=str(e))
    # "Opening" a file runs it, or whatever is registered for its type.
    if not p.is_dir():
        raise HTTPException(status_code=400, detail="That is not a folder")
    try:
        if os.name == "nt":
            os.startfile(str(p))  # type: ignore[attr-defined]  # nosec B606 - path contained to app-owned roots above
        elif sys.platform == "darwin":
            # `open` on macOS reveals the folder in Finder. Run as a
            # detached subprocess so we don't block the request, and
            # ignore exit codes — `open` returns 1 for "already open"
            # which isn't an error from the user's POV.
            # An application is a folder too, and `open` starts it: one
            # whose name ends like one is shown in its parent (-R). The
            # dot in "Release 2.91" or "St. Mary" is no extension.
            reveal = (["-R"] if re.fullmatch(r"\.[A-Za-z][A-Za-z0-9]*",
                                             p.suffix) else [])
            subprocess.Popen(["/usr/bin/open", *reveal, str(p)],  # nosec B603 - absolute binary, contained path, no shell
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        else:
            # Linux: best-effort xdg-open, with a webbrowser fallback for
            # systems where xdg-utils isn't installed.
            try:
                subprocess.Popen(["xdg-open", str(p)],  # nosec B603, B607 - xdg-open found on PATH by design; contained path, no shell
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            except FileNotFoundError:
                import webbrowser
                webbrowser.open(p.as_uri())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not open folder: {e}")
    return {"ok": True, "path": str(p)}
