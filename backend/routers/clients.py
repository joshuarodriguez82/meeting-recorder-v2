"""Client config, rename, reconciliation and knowledge routes (/clients/*)."""

import asyncio
from pathlib import Path
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel
from services import client_admin
from services._cloud_sync import CloudFileNotReadyError
from services.client_config_service import ClientConfig
from services import document_service

from routers import RouteTable, srv
from utils.client_names import same_client

routes = RouteTable()


@routes.get("/clients/config")
async def get_client_configs():
    svc = srv().svc
    svc.load_settings()
    def _do():
        return {
            name: {
                "export_folder": cfg.export_folder,
                "knowledge_folder": cfg.knowledge_folder,
                "display_name": cfg.display_name or name,
            }
            for name, cfg in svc.client_cfg_svc.get_all().items()
        }
    try:
        return await asyncio.to_thread(_do)
    except CloudFileNotReadyError as e:
        # The synced client_configs.json hasn't downloaded to this
        # device yet. 503 + the actionable message beats silently
        # returning {} (which read as "you have no clients").
        raise HTTPException(status_code=503, detail=str(e))


class ClientConfigDTO(BaseModel):
    # Optional + None-default (not "") so the endpoint can tell "field
    # omitted, leave it alone" apart from "field explicitly cleared".
    # LMA gap analysis 2026-08-07: the Designated Folder card and the
    # new Knowledge Folder card each PUT only the one field they own —
    # if this endpoint rebuilt ClientConfig from just the payload (the
    # pre-knowledge_folder behavior), saving a Designated Folder would
    # silently wipe out whatever Knowledge Folder was already saved and
    # vice versa.
    export_folder: Optional[str] = None
    knowledge_folder: Optional[str] = None


@routes.put("/clients/config/{client_name}")
async def put_client_config(client_name: str, payload: ClientConfigDTO):
    _reconcile_client = srv()._reconcile_client
    svc = srv().svc
    svc.load_settings()
    existing = svc.client_cfg_svc.get(client_name) or ClientConfig()

    folder = existing.export_folder
    if payload.export_folder is not None:
        folder = payload.export_folder.strip()
        # Validate a non-empty folder path so the user catches typos up
        # front rather than at the next recording when nothing shows up
        # there. A Designated Folder is an EXPORT target, so creating it
        # is correct — there's nothing there yet to lose.
        if folder:
            p = Path(folder).expanduser()
            try:
                p.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise HTTPException(
                    status_code=400,
                    detail=f"Can't create or access '{folder}': {e}",
                )
            folder = str(p)

    knowledge_folder = existing.knowledge_folder
    if payload.knowledge_folder is not None:
        knowledge_folder = payload.knowledge_folder.strip()
        # Unlike export_folder, a Knowledge Folder is the user's
        # EXISTING documents (SOWs, discovery notes, requirements
        # docs) — mkdir-ing it on a typo would silently create an empty
        # folder and mask the mistake instead of surfacing it. 400 with
        # a clear message so the user fixes the path instead.
        if knowledge_folder:
            p = Path(knowledge_folder).expanduser()
            if not p.is_dir():
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Knowledge folder '{knowledge_folder}' doesn't "
                        f"exist or isn't a directory."
                    ),
                )
            knowledge_folder = str(p)

    def _do():
        svc.client_cfg_svc.set(
            client_name,
            ClientConfig(
                export_folder=folder,
                knowledge_folder=knowledge_folder,
                display_name=existing.display_name,
            ),
        )
        # Backfill. Setting a Designated Folder used to apply only to
        # meetings recorded AFTER the change, so a user who filed a
        # back-catalogue found the folder holding a fraction of it
        # (2026-08-07). Reconciling here mirrors everything already
        # tagged to this client. Runs on the worker queue, so a slow or
        # offline Drive mount never blocks the response.
        return _reconcile_client(client_name)
    report = await asyncio.to_thread(_do)
    return {
        "ok": True,
        "export_folder": folder,
        "knowledge_folder": knowledge_folder,
        "queued": report.get("queued", 0),
        "mirrored": report.get("mirrored", 0),
        "exportable": report.get("exportable", 0),
    }


class ClientRenameRequest(BaseModel):
    new_name: str


class ProjectRenameRequest(BaseModel):
    old_name: str
    new_name: str


@routes.post("/clients/{client_name}/rename")
async def rename_client(client_name: str, req: ClientRenameRequest):
    """Rename a client, or MERGE it into an existing one.

    Merging is the operation that repairs the real failure this was
    built for: a client configured twice under a misspelling, with the
    meetings stranded on the typo. Renaming the config alone would have
    left them there, so this moves the session tags and the indexed
    documents too.

    Never deletes a recording.
    """
    _all_session_tags = srv()._all_session_tags
    _client_cfg_from_dict = srv()._client_cfg_from_dict
    _client_cfg_to_dict = srv()._client_cfg_to_dict
    _retag_sessions = srv()._retag_sessions
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.client_cfg_svc or not svc.session_svc:
        raise HTTPException(status_code=503, detail="Client store unavailable")

    configs = svc.client_cfg_svc.get_all() or {}
    try:
        plan = client_admin.plan_rename(
            client_name, req.new_name,
            existing_clients=list(configs.keys()),
            sessions=_all_session_tags())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if plan.is_noop:
        return {"ok": True, "merged": False, "sessions_retagged": 0,
                "documents_rekeyed": 0, "noop": True}

    def _do():
        # First: a moved meeting is queued for the hub right away, and
        # has to find the client's project under the new name.
        if svc.hub_push_svc:
            svc.hub_push_svc.client_renamed(plan.old, plan.new)
        source = svc.client_cfg_svc.get(plan.old)
        target = svc.client_cfg_svc.get(plan.new) if plan.is_merge else None
        if source is not None:
            merged = client_admin.merge_config(
                source=_client_cfg_to_dict(source),
                target=_client_cfg_to_dict(target) if target else None)
            svc.client_cfg_svc.set(
                plan.new, _client_cfg_from_dict(merged, plan.new))
            svc.client_cfg_svc.delete(plan.old)
        moved = _retag_sessions(plan.session_ids, client=plan.new)
        rekeyed = client_admin.rekey_documents(
            svc.session_svc.recordings_dir, plan.old, plan.new)
        return moved, rekeyed

    moved, rekeyed = await asyncio.to_thread(_do)
    if svc.search_svc:
        await asyncio.to_thread(svc.search_svc.invalidate)
    logger.info(
        f"Client {'merge' if plan.is_merge else 'rename'}: "
        f"{plan.old!r} -> {plan.new!r}, {moved} session(s), "
        f"{rekeyed} document(s)")
    return {"ok": True, "merged": plan.is_merge, "sessions_retagged": moved,
            "documents_rekeyed": rekeyed, "noop": False}


@routes.delete("/clients/{client_name}")
async def delete_client(client_name: str, untag_sessions: bool = False):
    """Remove a client's configuration, and optionally its meetings' tag.

    NEVER deletes a recording, in either mode. A client is a tag and
    some folder settings; the meetings are the user's data.
    """
    _all_session_tags = srv()._all_session_tags
    _retag_sessions = srv()._retag_sessions
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.client_cfg_svc or not svc.session_svc:
        raise HTTPException(status_code=503, detail="Client store unavailable")

    plan = client_admin.plan_delete(
        client_name, sessions=_all_session_tags(),
        untag_sessions=untag_sessions)

    def _do():
        svc.client_cfg_svc.delete(client_name)
        if svc.hub_push_svc:
            svc.hub_push_svc.client_deleted(client_name)
        return _retag_sessions(plan.session_ids, client="")

    untagged = await asyncio.to_thread(_do)
    if svc.search_svc:
        await asyncio.to_thread(svc.search_svc.invalidate)
    logger.info(f"Client deleted: {client_name!r}, {untagged} session(s) untagged")
    return {"ok": True, "sessions_untagged": untagged,
            "recordings_deleted": 0}


@routes.post("/clients/{client_name}/projects/rename")
async def rename_project(client_name: str, req: ProjectRenameRequest):
    """Rename a project within one client. Projects have no store of
    their own — they exist only as tags on sessions — so this is a
    retag and nothing else."""
    _all_session_tags = srv()._all_session_tags
    _retag_sessions = srv()._retag_sessions
    svc = srv().svc
    svc.load_settings()
    if not svc.session_svc:
        raise HTTPException(status_code=503, detail="Sessions unavailable")
    try:
        ids = client_admin.plan_project_rename(
            client_name, req.old_name, req.new_name,
            sessions=_all_session_tags())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    moved = await asyncio.to_thread(
        _retag_sessions, ids, project=req.new_name.strip())
    return {"ok": True, "sessions_retagged": moved}


@routes.delete("/clients/{client_name}/projects/{project_name}")
async def delete_project(client_name: str, project_name: str):
    """Clear a project tag from every session under this client. The
    meetings stay; only the label goes."""
    _all_session_tags = srv()._all_session_tags
    _retag_sessions = srv()._retag_sessions
    svc = srv().svc
    svc.load_settings()
    if not svc.session_svc:
        raise HTTPException(status_code=503, detail="Sessions unavailable")
    ids = client_admin.plan_project_delete(
        client_name, project_name, sessions=_all_session_tags())
    cleared = await asyncio.to_thread(_retag_sessions, ids, project="")
    return {"ok": True, "sessions_retagged": cleared, "recordings_deleted": 0}


@routes.get("/clients/{client_name}/export-status")
async def get_client_export_status(client_name: str):
    """How much of this client's library has reached its Designated
    Folder. Powers the "N of M mirrored" readout so a silent export
    failure can't hide the way it did before 2026-08-07."""
    _client_export_report = srv()._client_export_report
    svc = srv().svc
    svc.load_settings()
    try:
        return await asyncio.to_thread(_client_export_report, client_name)
    except CloudFileNotReadyError as e:
        raise HTTPException(status_code=503, detail=str(e))


@routes.post("/clients/{client_name}/reconcile")
async def reconcile_client_exports(client_name: str):
    """Queue an export for every meeting of this client whose artifacts
    are missing from the Designated Folder. Idempotent — the Sync now
    button. Safe to hammer; a fully-mirrored client queues nothing."""
    _reconcile_client = srv()._reconcile_client
    svc = srv().svc
    svc.load_settings()
    try:
        return await asyncio.to_thread(_reconcile_client, client_name)
    except CloudFileNotReadyError as e:
        raise HTTPException(status_code=503, detail=str(e))


@routes.post("/clients/{client_name}/knowledge/reindex")
async def reindex_client_knowledge(client_name: str):
    """Extract, chunk, and embed every supported document in this
    client's Knowledge Folder, then drop stale entries for documents
    that no longer exist. Invalidates the search cache afterward so the
    new chunks are searchable / citable in Q&A immediately."""
    _knowledge_embed_fn = srv()._knowledge_embed_fn
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    cfg = svc.client_cfg_svc.get(client_name) if svc.client_cfg_svc else None
    folder = (cfg.knowledge_folder if cfg else "") or ""
    if not folder:
        raise HTTPException(
            status_code=400,
            detail=(
                f"No knowledge folder configured for '{client_name}'. "
                "Set one from the client's Knowledge Folder card first."
            ),
        )
    if not Path(folder).expanduser().is_dir():
        raise HTTPException(
            status_code=400,
            detail=f"Knowledge folder '{folder}' doesn't exist or isn't a directory.",
        )

    embed_fn = _knowledge_embed_fn()
    if embed_fn is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "Semantic embedding isn't available (sentence-transformers "
                "not installed) — install it and restart to index documents."
            ),
        )

    def _do():
        recordings_dir = svc.session_svc.recordings_dir
        report = document_service.index_folder(
            folder, client_name, embed_fn, recordings_dir)
        removed = document_service.remove_stale(
            folder, client_name, recordings_dir)
        report["removed_stale"] = removed
        return report

    try:
        report = await asyncio.to_thread(_do)
    except Exception as e:
        logger.exception(f"Knowledge reindex failed for '{client_name}'")
        raise HTTPException(status_code=500, detail=str(e))

    if svc.search_svc:
        await asyncio.to_thread(svc.search_svc.invalidate)
    return report


@routes.get("/clients/{client_name}/knowledge")
async def get_client_knowledge_status(client_name: str):
    """Status without reindexing — configured folder, whether it's
    currently reachable, and how much of this client's document index
    is on disk. Cheap: reads doc_index JSON sidecars, no embedding, and
    never touches a legacy .pkl (see services/document_service.py) —
    those are ignored here exactly like anywhere else in the app."""
    svc = srv().svc
    svc.load_settings()
    cfg = svc.client_cfg_svc.get(client_name) if svc.client_cfg_svc else None
    folder = (cfg.knowledge_folder if cfg else "") or ""

    def _do():
        indexed_docs = 0
        total_chunks = 0
        if svc.session_svc:
            doc_dir = Path(svc.session_svc.recordings_dir) / "doc_index"
            if doc_dir.is_dir():
                import json as _json
                for f in doc_dir.glob("doc_*.json"):
                    try:
                        payload = _json.loads(f.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if not same_client(payload.get("client"), client_name):
                        continue
                    indexed_docs += 1
                    total_chunks += len(payload.get("chunks") or [])
        present = bool(folder) and Path(folder).expanduser().is_dir()
        # What is ACTUALLY in the folder, not just what the index knows
        # about. Without this, "nothing is indexed" and "the folder is
        # empty" are the same answer — which is how an install ran for
        # months with 20 clients reporting 0 documents while their
        # folders were full. See document_service.scan_folder.
        scan = document_service.scan_folder(folder) if present else {
            "indexable": 0, "unsupported": 0, "capped": False,
            "unreadable": True,
        }
        indexable = int(scan["indexable"])
        return {
            "client": client_name,
            "knowledge_folder": folder,
            "folder_present": present,
            "indexed_documents": indexed_docs,
            "total_chunks": total_chunks,
            # Files sitting in the folder right now.
            "files_indexable": indexable,
            "files_unsupported": int(scan["unsupported"]),
            "scan_capped": bool(scan["capped"]),
            # The number that matters: indexable files the index has
            # never seen. Indexing only runs when the folder is SET, so
            # anything added afterwards sits here until someone
            # reindexes — and nothing used to say so.
            "unindexed_documents": max(0, indexable - indexed_docs),
        }

    return await asyncio.to_thread(_do)
