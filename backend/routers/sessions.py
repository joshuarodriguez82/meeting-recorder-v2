"""
Session library: list, diagnostics, archive, read, edit and delete a
session, its audio and screenshots, and speaker edits within a session
(/sessions, /sessions/{session_id}/...).
"""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel

from core.media_import import AUDIO_EXTS, AUDIO_TYPES
from routers import RouteTable, edit_session, srv

routes = RouteTable()


@routes.get("/sessions")
async def list_sessions():
    _auto_processed_sessions = srv()._auto_processed_sessions
    svc = srv().svc
    # Reading every session JSON off disk can be slow with lots of
    # sessions — 50+ sessions × small file reads adds up. Run off-loop.
    def _do():
        svc.load_settings()
        return svc.session_svc.list_sessions()
    rows = await asyncio.to_thread(_do)
    # Live, not from disk: whether the background pipeline is running
    # for the session right now. The on-disk auto_process_pending marker
    # outlives a crash by design, so it can't answer this.
    for row in rows:
        row["processing_now"] = row.get("session_id") in _auto_processed_sessions
    return rows


# Declared BEFORE /sessions/{session_id} for the same reason as the
# note below — the dynamic pattern matches the literal segment
# "diagnostics" and would 404 as a missing session.
@routes.get("/sessions/diagnostics")
async def sessions_diagnostics():
    """Where the app is looking for sessions, how many files each root
    holds, and what it had to skip.

    Every skip in list_sessions() is otherwise silent — an un-hydrated
    cloud placeholder, truncated JSON, or a non-dict file is logged and
    dropped, which looks exactly like "you have no sessions". Three
    separate field reports have now traced back to that ambiguity, so
    the numbers are queryable instead of buried in a log file.
    """
    svc = srv().svc
    svc.load_settings()
    # scan_report() is the single source for primary_dir / visible_in_app
    # (see its docstring, field report 2026-08-10) — this handler is a
    # thin off-loop pass-through, not a second place that computes them.
    return await asyncio.to_thread(svc.session_svc.scan_report)


# IMPORTANT: declare this BEFORE @app.get("/sessions/{session_id}").
# FastAPI matches routes in registration order; the dynamic {session_id}
# pattern matches literal segments too, so a later /sessions/unprocessed
# declaration is dead — every request falls into the catch-all, which
# tries to load session_unprocessed.json and returns 404. Keeps the
# "X sessions awaiting processing" badge + the unprocessed-toast working.
@routes.get("/sessions/unprocessed")
async def unprocessed_sessions():
    """
    Return sessions that have audio on disk but no transcript yet. Frontend
    polls this to show an "X sessions awaiting processing" badge + a Windows
    toast notification when the count goes up.
    """
    svc = srv().svc
    def _do():
        svc.load_settings()
        results = []
        for s in svc.session_svc.list_sessions():
            if s.get("audio_exists") and not s.get("has_transcript"):
                results.append({
                    "session_id": s["session_id"],
                    "display_name": s["display_name"],
                    "started_at": s.get("started_at"),
                    "duration_s": s.get("duration_s", 0),
                    "client": s.get("client", ""),
                    "project": s.get("project", ""),
                })
        return results
    return await asyncio.to_thread(_do)


# Declared BEFORE @app.get("/sessions/{session_id}") for the same reason
# as /sessions/diagnostics and /sessions/unprocessed above — the dynamic
# {session_id} pattern matches a single literal path segment too, so a
# later declaration here would be dead and 404 as "session not found"
# (field report 2026-08-07: /sessions/diagnostics itself was caught by
# exactly this ~900 lines too late).
@routes.get("/sessions/archive-status")
async def get_archive_status():
    """Status of the roaming Session Archive: configured folder, whether
    it's currently reachable, and how many sessions are on each side.
    Polled by the Session Archive card in Settings after load and after
    every Sync now click."""
    _archive_status_report = srv()._archive_status_report
    svc = srv().svc
    svc.load_settings()
    return await asyncio.to_thread(_archive_status_report)


@routes.post("/sessions/archive/sync")
async def sync_archive():
    """"Sync now" — queue every local session missing from the Session
    Archive, then return the refreshed status. Idempotent: a fully
    archived library queues 0 and the status comes back unchanged."""
    _archive_status_report = srv()._archive_status_report
    _reconcile_archive = srv()._reconcile_archive
    svc = srv().svc
    svc.load_settings()
    queued = await asyncio.to_thread(_reconcile_archive)
    report = await asyncio.to_thread(_archive_status_report)
    return {**report, "queued": queued}


@routes.get("/sessions/{session_id}")
async def get_session(session_id: str):
    _auto_processed_sessions = srv()._auto_processed_sessions
    svc = srv().svc
    def _do():
        svc.load_settings()
        return svc.session_svc.load(session_id)
    data = await asyncio.to_thread(_do)
    if not data:
        raise HTTPException(status_code=404, detail="Session not found")
    # See list_sessions: live, so the meeting window can show the run
    # in progress instead of offering Process.
    data["processing_now"] = session_id in _auto_processed_sessions
    return data


@routes.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    svc = srv().svc
    svc.load_settings()

    def _delete() -> None:
        # Processing that is under way must not write it again.
        srv()._DELETED_SESSIONS.add(session_id)
        svc.session_svc.delete(session_id)
    await edit_session(_delete)
    # Drop the search cache so the in-memory chunk matrix stops
    # answering Q&A with citations pointing at a session that no longer
    # exists.
    #
    # Field report 2026-08-07 (bug 2b): SessionService.delete() now
    # removes the session's embedding sidecar itself (across every root,
    # not just the primary dir — see SessionService.delete's docstring),
    # so by the time delete_session_index() ran here its file-exists
    # check always failed and it silently skipped invalidate(). The
    # sidecar was correctly gone from disk, but the OLD in-memory matrix
    # stayed loaded until something else happened to invalidate it — the
    # search index kept answering with citations that 404'd.
    # invalidate() is unconditional and cheap (it only drops a cache,
    # index_session() rebuilds it lazily on next query), so call it
    # regardless of whether a file happened to still be there to delete.
    if svc.search_svc:
        await asyncio.to_thread(svc.search_svc.invalidate)
    # And the commitments sidecar — same reasoning. Stale commitments
    # pointing at a deleted session would surface in the tracker.
    if svc.commitments_svc:
        await asyncio.to_thread(
            svc.commitments_svc.delete_session_commitments, session_id)
    # Drop any item-status overrides (follow-up "done" / decision status)
    # so a re-imported session with the same ID starts clean.
    if svc.item_status_svc:
        await asyncio.to_thread(
            svc.item_status_svc.delete_for_session, session_id)
    return {"ok": True}


@routes.get("/sessions/{session_id}/audio")
async def get_session_audio(session_id: str):
    """Stream the session's audio file so the UI can play it in an <audio> element."""
    _raise_if_finalizing_dict = srv()._raise_if_finalizing_dict
    _resolve_within_scan_roots = srv()._resolve_within_scan_roots
    logger = srv().logger
    svc = srv().svc
    from fastapi.responses import FileResponse
    svc.load_settings()
    data = await asyncio.to_thread(svc.session_svc.load, session_id)
    if not data:
        raise HTTPException(status_code=404, detail="Session not found")
    # A session mid-finalize has no playable file at audio_path YET —
    # that's not the same as "not found". Tell the truth (still
    # finalizing / finalize failed) instead of a bare 404 that reads as
    # an empty/lost recording. See _finalize_status_detail.
    _raise_if_finalizing_dict(data)
    audio_path = data.get("audio_path")
    resolved = _resolve_within_scan_roots(audio_path)
    if resolved is None:
        if audio_path:
            logger.warning(
                "Refusing to serve audio for session %s: %r is outside "
                "the configured recordings/archive roots",
                session_id, audio_path)
        raise HTTPException(status_code=404, detail="Audio file not found")
    # The recordings folder also holds settings and transcripts.
    if resolved.suffix.lower() not in AUDIO_EXTS or not resolved.is_file():
        raise HTTPException(status_code=404, detail="Audio file not found")
    return FileResponse(
        str(resolved), media_type=AUDIO_TYPES[resolved.suffix.lower()],
        filename=resolved.name)


@routes.get("/sessions/{session_id}/screenshots/{index}")
async def get_session_screenshot(session_id: str, index: int):
    """Serve one screenshot the user captured during this session, by
    its position in the session's screenshots list.

    Serving by index (rather than accepting an arbitrary path from the
    client) only stops the CALLER from choosing an arbitrary index —
    it does NOT by itself prevent path traversal, because the path at
    that index still comes from the session's JSON file, and those
    files are synced between machines through cloud storage (so a
    tampered or corrupted JSON is not fully trusted input). Containment
    under a configured recordings/archive root is what actually closes
    the traversal surface; the index just narrows which of the
    session's own entries can be requested.
    """
    _resolve_within_scan_roots = srv()._resolve_within_scan_roots
    logger = srv().logger
    svc = srv().svc
    from fastapi.responses import FileResponse
    svc.load_settings()
    data = await asyncio.to_thread(svc.session_svc.load, session_id)
    if not data:
        raise HTTPException(status_code=404, detail="Session not found")
    shots = list(data.get("screenshots") or [])
    if index < 0 or index >= len(shots):
        raise HTTPException(status_code=404, detail="Screenshot not found")
    raw_path = shots[index]
    resolved = _resolve_within_scan_roots(raw_path)
    if resolved is None:
        logger.warning(
            "Refusing to serve screenshot for session %s: %r is outside "
            "the configured recordings/archive roots",
            session_id, raw_path)
        raise HTTPException(status_code=404, detail="Screenshot not found")
    if not resolved.is_file():
        raise HTTPException(status_code=404,
                            detail="Screenshot file missing on disk")
    media = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".webp": "image/webp",
    }.get(resolved.suffix.lower(), "application/octet-stream")
    return FileResponse(str(resolved), media_type=media, filename=resolved.name)


class SessionPatchRequest(BaseModel):
    display_name: Optional[str] = None
    client: Optional[str] = None
    project: Optional[str] = None
    template: Optional[str] = None
    notes: Optional[str] = None


@routes.patch("/sessions/{session_id}")
async def patch_session(session_id: str, req: SessionPatchRequest):
    """Update editable session metadata (name, tags, template, notes)."""
    return await edit_session(_patch, session_id, req)


def _patch(session_id: str, req: SessionPatchRequest) -> dict:
    _auto_export_to_client = srv()._auto_export_to_client
    _queue_hub_push = srv()._queue_hub_push
    svc = srv().svc
    svc.load_settings()
    session = svc.session_svc.load_full(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    old_client = session.client
    if req.display_name is not None:
        session.display_name = req.display_name
    if req.client is not None:
        session.client = req.client
        # The user just decided. Drop any auto-tagging provenance —
        # leaving "Auto-tagged from the meeting title" attached to a
        # value the user corrected by hand is worse than no label.
        session.client_source = None
        session.client_source_detail = None
    if req.project is not None:
        session.project = req.project
    if req.template is not None:
        session.template = req.template
    if req.notes is not None:
        session.notes = req.notes
    # A recording in progress is saved from its in-memory session when it
    # stops, overwriting this file. The record screen renames and tags
    # the meeting mid-call through this endpoint, and those edits were
    # lost at Stop; apply them to the live object as well.
    srv()._edit_unsaved(
        session_id, display_name=req.display_name, client=req.client,
        project=req.project, template=req.template, notes=req.notes)
    svc.session_svc.save(session)
    # Tagging an already-processed meeting to a client is the single most
    # common way a session acquires a Designated Folder, and until
    # 2026-08-07 it exported nothing — the artifacts stayed local
    # forever. display_name matters too: it's the filename stem, so a
    # rename means a new set of files is owed.
    if (req.client is not None or req.project is not None
            or req.display_name is not None):
        _auto_export_to_client(session)
    # The hub's record carries the title and the project too.
    if (session.client != old_client or req.project is not None
            or req.display_name is not None):
        _queue_hub_push(session_id)
    return {"ok": True}


class SpeakerRenameRequest(BaseModel):
    display_name: str
    # When True, also create / update a persistent SpeakerProfile so future
    # sessions auto-recognize this voice. Default True — almost always
    # what the user wants; set False for one-off relabels (typo fixes).
    save_profile: bool = True


@routes.patch("/sessions/{session_id}/speakers/{speaker_id}")
async def rename_speaker(session_id: str, speaker_id: str, req: SpeakerRenameRequest):
    """Rename a speaker on a session.

    Side effects when save_profile=True (the default):
      - If the speaker was already linked to a profile, refine + rename it.
      - Else if the new name matches an existing profile (case-insensitive),
        link this speaker to that profile.
      - Else create a fresh profile from this speaker's centroid.

    For sessions processed before the fingerprinting feature shipped (no
    stored embedding), we transparently backfill the embedding now from
    the saved audio file. That makes the rename behave the same way for
    old and new sessions — the user doesn't need to know about the
    history of when fingerprinting got added.

    Response includes `profile_action` so the frontend toast can be
    honest about what happened: "created", "linked", "refined" (existing
    match got better), or "skipped" (no audio / no centroid available).
    """
    voices = await asyncio.to_thread(
        _voices_to_add, session_id, speaker_id) if req.save_profile else {}
    return await edit_session(
        _rename_speaker, session_id, speaker_id, req, voices)


def _voices_to_add(session_id: str, speaker_id: str) -> dict:
    """The voiceprints an older meeting lacks, by speaker. Takes a model
    load and a read of the whole audio, so no other edit waits for it."""
    svc = srv().svc
    svc.load_settings()
    session = svc.session_svc.load_full(session_id)
    speaker = session.speakers.get(speaker_id) if session else None
    if not svc.speaker_profile_svc or speaker is None or speaker.embedding:
        return {}
    lacking = [k for k, sp in session.speakers.items() if not sp.embedding]
    try:
        srv()._ensure_session_embeddings(session)
    except Exception as e:
        srv().logger.exception(f"Embedding backfill failed: {e}")
    return {k: session.speakers[k].embedding for k in lacking
            if session.speakers[k].embedding}


def _rename_speaker(session_id: str, speaker_id: str,
                    req: SpeakerRenameRequest, voices: dict) -> dict:
    _missing_fingerprint_reason = srv()._missing_fingerprint_reason
    _save_voice_profile = srv()._save_voice_profile
    _serialize_speaker = srv()._serialize_speaker
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    session = svc.session_svc.load_full(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if speaker_id not in session.speakers:
        # A label that is not here is usually one a merge just removed
        # (field repro 2026-09-10: a merge succeeded, the view failed to
        # refresh, and the next click reported this against a speaker
        # that no longer existed). Say what to do about it, or the
        # message points at nothing the user can act on.
        raise HTTPException(
            status_code=404,
            detail=("That speaker is no longer on this session — they were "
                    "most likely merged into another one. Reopen the "
                    "meeting to see the current list."))

    new_name = req.display_name.strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="display_name cannot be empty")

    speaker = session.speakers[speaker_id]
    speaker.display_name = new_name
    speaker.match_confirmed = True

    profile_action: str = "skipped"
    skip_reason: Optional[str] = None

    if not req.save_profile:
        skip_reason = "save_profile=false on the request"
    elif not svc.speaker_profile_svc:
        skip_reason = "speaker_profile_svc not initialised"
    else:
        # Lazy backfill for legacy sessions, once per session: the
        # voiceprints then persist with the session JSON.
        for key, voice in voices.items():
            if key in session.speakers and not session.speakers[key].embedding:
                session.speakers[key].embedding = voice

        if not speaker.embedding:
            # WHY, not two guesses. This used to emit a fixed string
            # naming both "spoke for under 1.5s" and "audio missing
            # from disk" without testing either, so a speaker with 422
            # segments was told they may have spoken too briefly
            # (field report 2026-09-10). Same defect as the "Add API
            # keys" message core/model_status.py exists for: a state
            # the code could not see, asserted as a diagnosis.
            skip_reason = _missing_fingerprint_reason(session, speaker)
        else:
            import numpy as np
            emb = np.asarray(speaker.embedding, dtype=np.float32)
            profile_action = _save_voice_profile(
                session, speaker, new_name, emb, rename_linked=True)
            speaker.match_confidence = None

    svc.session_svc.save(session)
    srv()._queue_hub_push(session_id)
    return {
        "ok": True,
        "speaker": _serialize_speaker(speaker),
        # What we did with the persistent SpeakerProfile store:
        #   "created" — new profile created from this speaker's centroid
        #   "linked"  — linked to an existing profile with the same name
        #   "refined" — already-linked profile got the new centroid blended in
        #   "skipped" — couldn't fingerprint (see profile_skip_reason)
        "profile_action": profile_action,
        "profile_skip_reason": skip_reason,
    }


class SpeakerConfirmRequest(BaseModel):
    # Pass the expected profile_id so a stale confirm from an old UI
    # state can't accidentally confirm a different match if the
    # backend re-ran fingerprinting in the meantime.
    profile_id: str


@routes.post("/sessions/{session_id}/speakers/{speaker_id}/confirm")
async def confirm_speaker_match(
    session_id: str, speaker_id: str, req: SpeakerConfirmRequest,
):
    """Accept the auto-match: the speaker really is the suggested
    profile. Refines the profile centroid via the running mean."""
    return await edit_session(_confirm_match, session_id, speaker_id, req)


def _confirm_match(session_id: str, speaker_id: str,
                   req: SpeakerConfirmRequest) -> dict:
    _serialize_speaker = srv()._serialize_speaker
    svc = srv().svc
    svc.load_settings()
    session = svc.session_svc.load_full(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if speaker_id not in session.speakers:
        # A label that is not here is usually one a merge just removed
        # (field repro 2026-09-10: a merge succeeded, the view failed to
        # refresh, and the next click reported this against a speaker
        # that no longer existed). Say what to do about it, or the
        # message points at nothing the user can act on.
        raise HTTPException(
            status_code=404,
            detail=("That speaker is no longer on this session — they were "
                    "most likely merged into another one. Reopen the "
                    "meeting to see the current list."))
    speaker = session.speakers[speaker_id]
    if speaker.profile_id != req.profile_id:
        raise HTTPException(
            status_code=409,
            detail=("This speaker's profile changed since the page loaded. "
                    "Refresh and try again."),
        )
    if not svc.speaker_profile_svc or not speaker.embedding:
        raise HTTPException(
            status_code=400,
            detail="No fingerprint to confirm. (Was this session processed "
                   "before speaker fingerprinting was enabled?)",
        )
    import numpy as np
    emb = np.asarray(speaker.embedding, dtype=np.float32)
    profile = svc.speaker_profile_svc.confirm_match(
        req.profile_id, emb, session.session_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    speaker.match_confirmed = True
    speaker.match_confidence = None
    svc.session_svc.save(session)
    return {"ok": True, "speaker": _serialize_speaker(speaker)}


@routes.post("/sessions/{session_id}/speakers/{speaker_id}/reject")
async def reject_speaker_match(session_id: str, speaker_id: str):
    """Reject the auto-match. Resets the speaker to an unlabeled
    SPEAKER_XX state. Does NOT touch the profile — other sessions of
    the same person stay valid; only THIS speaker is unlinked."""
    return await edit_session(_reject_match, session_id, speaker_id)


def _reject_match(session_id: str, speaker_id: str) -> dict:
    _serialize_speaker = srv()._serialize_speaker
    svc = srv().svc
    svc.load_settings()
    session = svc.session_svc.load_full(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if speaker_id not in session.speakers:
        # A label that is not here is usually one a merge just removed
        # (field repro 2026-09-10: a merge succeeded, the view failed to
        # refresh, and the next click reported this against a speaker
        # that no longer existed). Say what to do about it, or the
        # message points at nothing the user can act on.
        raise HTTPException(
            status_code=404,
            detail=("That speaker is no longer on this session — they were "
                    "most likely merged into another one. Reopen the "
                    "meeting to see the current list."))
    speaker = session.speakers[speaker_id]
    speaker.profile_id = None
    speaker.match_confidence = None
    speaker.match_confirmed = False
    speaker.display_name = speaker.speaker_id  # back to "SPEAKER_XX"
    svc.session_svc.save(session)
    srv()._queue_hub_push(session_id)
    return {"ok": True, "speaker": _serialize_speaker(speaker)}


@routes.get("/sessions/{session_id}/speakers/merge-suggestions")
async def suggest_speaker_merges(session_id: str):
    """Pairs of speakers on this session that sound like one person.

    A suggestion, never an action. ECAPA scores the same person 0.7-0.95
    and different people 0.3-0.5, which is a good enough separation to
    ask about and nowhere near good enough to rewrite a transcript on.
    """
    _owner_label = srv()._owner_label
    _speaker_facts = srv()._speaker_facts
    svc = srv().svc
    svc.load_settings()
    session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    from core.speaker_merge import suggest_merges
    facts = _speaker_facts(session)
    groups = suggest_merges(facts, owner_label=_owner_label())
    by_id = {f.speaker_id: f for f in facts}
    return {
        "suggestions": [
            {
                **group.as_dict(),
                "names": [
                    (by_id[sid].display_name or sid)
                    for sid in (group.into, *group.absorb)
                    if sid in by_id
                ],
            }
            for group in groups
        ],
        # Speakers with under 1.5s of speech never get a centroid
        # (core/speaker_embeddings.MIN_TOTAL_SECONDS), so the absence of
        # a suggestion for them is a missing measurement, not a verdict.
        # Say so rather than let an empty list read as "checked, fine".
        "unfingerprinted": sorted(
            f.speaker_id for f in facts if not f.embedding),
    }


class SpeakerMergeRequest(BaseModel):
    #: Labels to absorb. They stop existing; their segments become
    #: `into`.
    speaker_ids: list[str]
    #: Surviving label. Optional — omitted, core/speaker_merge picks the
    #: one a reader would want kept (a confirmed name, then any name,
    #: then a linked profile, then the most speech).
    into: Optional[str] = None
    #: Name for the merged speaker. Omitted, whichever half had a real
    #: name keeps it.
    display_name: Optional[str] = None


@routes.post("/sessions/{session_id}/speakers/merge")
async def merge_session_speakers(session_id: str, req: SpeakerMergeRequest):
    """Merge two or more speakers on one session into a single person.

    The transcript is rewritten and saved, and the export is re-queued
    so the Designated Folder copy stops disagreeing with the app.

    The summary, action items and decisions are NOT regenerated here —
    they are LLM output, they cost money, and a merge is often one of
    several corrections someone makes in a sitting. Reprocess when the
    names are right.
    """
    return await edit_session(_merge_speakers, session_id, req)


def _merge_speakers(session_id: str, req: SpeakerMergeRequest) -> dict:
    _apply_speaker_merge = srv()._apply_speaker_merge
    _auto_export_to_client = srv()._auto_export_to_client
    _refine_profile_after_merge = srv()._refine_profile_after_merge
    _serialize_speaker = srv()._serialize_speaker
    _speaker_facts = srv()._speaker_facts
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    session = svc.session_svc.load_full(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    from core.speaker_merge import choose_target

    requested = [s for s in dict.fromkeys(req.speaker_ids) if s]
    if len(requested) < 2 and not (req.into and requested):
        raise HTTPException(
            status_code=400,
            detail="Merging needs at least two speakers.")

    unknown = [s for s in requested + ([req.into] if req.into else [])
               if s not in session.speakers]
    if unknown:
        raise HTTPException(
            status_code=404,
            detail=f"Not on this session: {', '.join(sorted(set(unknown)))}")

    if req.into:
        into = req.into
        absorb = [s for s in requested if s != into]
    else:
        facts = {f.speaker_id: f for f in _speaker_facts(session)}
        into = choose_target([facts[s] for s in requested])
        absorb = [s for s in requested if s != into]
    if not absorb:
        raise HTTPException(
            status_code=400,
            detail="Merging needs at least two different speakers.")

    try:
        result = _apply_speaker_merge(
            session, into, absorb, req.display_name)
    except ValueError as e:
        # The caller's idea of the session and the session on disk have
        # diverged — a stale dialog, or a concurrent reprocess.
        raise HTTPException(status_code=409, detail=str(e))

    survivor = session.speakers[into]
    _refine_profile_after_merge(session, survivor)
    svc.session_svc.save(session)
    _auto_export_to_client(session, copy_audio=False)
    srv()._queue_hub_push(session_id)
    logger.info(
        "Merged %s into %s on %s by request: %d segments now read as %r",
        ", ".join(result["absorbed"]), into, session_id,
        result["segments_moved"], result["display_name"])
    return {
        "ok": True,
        "merge": result,
        "speaker": _serialize_speaker(survivor),
        "speakers": {sid: _serialize_speaker(sp)
                     for sid, sp in session.speakers.items()},
    }
