"""
Session processing routes: import a recording, catch up, run the
processing pipeline, and the summary, action-item, requirement, decision
and structured-extraction passes (/sessions/import,
/sessions/{session_id}/...).
"""

import asyncio
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class ImportSessionRequest(BaseModel):
    #: The recording (audio or video). May be empty when a transcript
    #: is imported on its own.
    file_path: str = ""
    #: A Teams / Zoom transcript (.vtt, .srt, .docx) — with the
    #: recording, or alone.
    transcript_path: str = ""
    display_name: str = ""
    client: str = ""
    project: str = ""
    template: str = ""
    #: Transcribe, identify speakers and summarise straight away, the
    #: same background pipeline a finished recording gets.
    process: bool = False


@routes.post("/sessions/import")
async def import_session(req: ImportSessionRequest):
    """
    Import a recording made elsewhere — audio, or a video such as a
    Teams / Zoom .mp4 — as a new session. A video's sound track is
    extracted to the recordings folder (core/media_import); the original
    file is left where it is. With ``process`` the full pipeline starts
    in the background and the session fills in as it finishes, exactly
    like a recording that just stopped.
    """
    _after_import = srv()._after_import
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()

    def _do():
        session = svc.session_svc.import_from_file(
            source_path=req.file_path,
            display_name=req.display_name,
            client=req.client,
            project=req.project,
            template=req.template,
            transcript_path=req.transcript_path,
        )
        # No enqueue here: v2.19+ never copies the raw WAV to a network
        # folder. Once the user processes this imported session, the
        # transcript/summary/extractions will enqueue themselves.
        return session

    try:
        session = await asyncio.to_thread(_do)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Import session failed")
        raise HTTPException(status_code=500, detail=str(e))
    from core import media_import
    is_video = media_import.is_video(req.file_path)
    learn = bool(req.transcript_path and req.file_path and session.segments)
    if is_video or req.process or learn:
        srv()._in_background(_after_import(
            session.session_id, req.file_path if is_video else "",
            req.process))
    return {"ok": True, "session_id": session.session_id,
            "processing": bool(req.process),
            "slides": is_video,
            "duration_s": getattr(session, "audio_actual_duration_s", None),
            # From an imported transcript: named speakers, and anything
            # the user should know about how it was used.
            "speakers": [sp.display_name for sp in session.speakers.values()],
            "notes": list(getattr(session, "import_notes", []) or [])}


@routes.post("/sessions/{session_id}/catch-up")
async def make_catch_up(session_id: str):
    """Make (or remake) the "what I missed" brief for any processed
    meeting, and re-export the meeting's files so it lands in the
    client folder too."""
    _export_after_processing = srv()._export_after_processing
    _llm_notes = srv()._llm_notes
    _make_catch_up = srv()._make_catch_up
    svc = srv().svc
    svc.load_settings()
    if not svc.summarizer:
        raise HTTPException(status_code=400, detail=svc.no_ai())
    session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if not session.segments:
        raise HTTPException(status_code=400,
                            detail="Process the meeting first — there's no "
                                   "transcript to catch up on.")
    stage = await _make_catch_up(session, session.full_transcript(),
                                 _llm_notes(session))
    if not stage.startswith("ok"):
        raise HTTPException(status_code=502,
                            detail=f"Couldn't write the brief: {stage}")
    await asyncio.to_thread(srv()._save_after_work, session)
    # Swallows its own failures; reconciliation is the safety net.
    await asyncio.to_thread(_export_after_processing, session_id)
    return {"ok": True, "catch_up": session.catch_up}


@routes.post("/sessions/{session_id}/process")
async def process_session(session_id: str):
    _PROCESSING_LOCK = srv()._PROCESSING_LOCK
    _auto_export_to_client = srv()._auto_export_to_client
    _auto_extract_commitments = srv()._auto_extract_commitments
    _auto_identify_and_save_speakers = srv()._auto_identify_and_save_speakers
    _auto_processed_sessions = srv()._auto_processed_sessions
    _raise_if_finalizing = srv()._raise_if_finalizing
    auto_merge_split_speakers = srv().auto_merge_split_speakers
    logger = srv().logger
    svc = srv().svc
    # The background pipeline (after a recording stops, or an import) is
    # already on it. A second run transcribed the same audio again and
    # raced the first one's saves: field log 2026-10-02, an imported
    # video processed twice two minutes apart because the meeting
    # window still offered Process while the background run was going.
    if session_id in _auto_processed_sessions:
        raise HTTPException(
            status_code=409,
            detail="This meeting is already being processed in the "
                   "background. It updates when that finishes.")
    svc.load_settings()
    # In-flight indicator for /recording/status — see Services._begin_
    # processing. `finally` guarantees this releases on every exit path:
    # the fast 400s below, a 404, the transcribe/diarize failure branch,
    # AND an exception raised anywhere in between (network blip mid-
    # export, a crash inside an asyncio.create_task's awaited setup,
    # etc). Without the `finally` this would be the exact bug it fixes,
    # just moved from `current_status` to a new flag.
    svc._begin_processing()
    try:
        # Fail fast with a helpful message BEFORE trying to load models — if
        # API keys aren't set, models can't load and the user sees a cryptic
        # "Process failed" toast. Show them where to fix it instead.
        if not svc.settings or not svc.settings.is_configured:
            missing = []
            if not (svc.settings and svc.settings.anthropic_api_key):
                missing.append("Anthropic API key (get at console.anthropic.com)")
            if not (svc.settings and svc.settings.hf_token):
                missing.append(
                    "HuggingFace token (get at huggingface.co/settings/tokens, "
                    "then accept model terms at huggingface.co/pyannote/speaker-"
                    "diarization-3.1 and huggingface.co/pyannote/segmentation-3.0)"
                )
            raise HTTPException(
                status_code=400,
                detail=(
                    "API keys not configured. Open Settings → paste the "
                    "required tokens → Save. Missing: " + "; ".join(missing)
                ),
            )
        # ensure_models_loaded is blocking (imports torch etc.) — thread it
        await asyncio.to_thread(svc.ensure_models_loaded)
        session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        # Finalize still running or already known to have failed — tell
        # the truth about which, instead of letting the "audio file
        # missing" RuntimeError further down claim it was moved/deleted/
        # not synced. See _finalize_status_detail's module comment.
        # Still recording: the WAV is being streamed to the temp capture
        # dir and is only merged to session.audio_path on stop, so the
        # file genuinely isn't there yet. Without this guard we fall
        # through to _ensure_audio_available / copy_audio_to_local_for_
        # processing, whose "missing — moved, deleted, or not yet synced
        # down from the cloud" RuntimeError names three causes that all
        # imply the recording is lost, and omits the real one: not
        # written yet. Same reasoning as _raise_if_finalizing directly
        # below, one window earlier. Field repro 2026-08-25.
        _rec = svc.recording_svc
        if (
            _rec is not None
            and _rec.is_recording
            and _rec.current_session is not None
            and _rec.current_session.session_id == session_id
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "This session is still recording. Stop the recording "
                    "first — its audio is written to disk on stop, and "
                    "then it can be processed."
                ),
            )
        _raise_if_finalizing(session)
        # Serialize the shared-state transcribe/diarize stage — see
        # _PROCESSING_LOCK. Without this, a manual re-process here racing a
        # background auto-process cross-contaminates session transcripts.
        try:
            async with _PROCESSING_LOCK:
                # DATA-LOSS FIX (2026-06-15): pass session EXPLICITLY into
                # process_session(). The old `set_session(...)` + parameter-
                # less process_session() pair mutated the shared
                # recording_svc._session reference, which a concurrent
                # start_recording would then reassign — and the in-flight
                # process_session would write segments onto the WRONG
                # session object. set_session() still exists for legitimate
                # external-session callers (recovery), but the processing
                # path doesn't need it now that process_session takes the
                # session as a parameter. svc.current_session also stays —
                # it's used by status / live-transcript endpoints that
                # genuinely want "the actively-recording session".
                svc.current_session = session
                result = await svc.recording_svc.process_session(session)
            # Auto-name speakers from explicit introductions / direct-address
            # hand-offs and persist their voiceprints to the known-speakers
            # store so the next meeting auto-matches them. Best-effort — a
            # failure here must not block saving the processed session.
            try:
                await _auto_identify_and_save_speakers(result)
            except Exception as e:
                logger.warning(f"auto speaker identification skipped: {e}")
            # Collapse a participant the diarizer split in two, now that
            # both the profile matches and the LLM's names are in. Runs
            # here rather than at diarization time because "same name"
            # and "same profile" are the only evidence certain enough to
            # act on, and neither exists until identification has run.
            auto_merge_split_speakers(result)
            await asyncio.to_thread(
                srv()._save_after_work, result, transcribed=True)
            _auto_export_to_client(result, copy_audio=False)
            # Build the semantic-search index entry for this session in the
            # background. Non-fatal: if sentence-transformers is missing or
            # the index pass fails, the session is still saved and full-text
            # search keeps working — only the semantic search "knows" about
            # one fewer session until the user re-runs the backfill.
            if svc.search_svc:
                srv()._in_background(asyncio.to_thread(
                    svc.search_svc.index_session, result.session_id))
            # Extract commitments in the background too (Claude pass over
            # the transcript). Same fire-and-forget pattern as semantic
            # indexing — if the LLM is unavailable or the model returns
            # bad JSON, the commitments tracker just shows fewer entries.
            srv()._in_background(_auto_extract_commitments(result))
            return {"ok": True, "segments": len(result.segments),
                    "speakers": len(result.speakers)}
        except Exception as e:
            logger.exception("Process failed")
            raise HTTPException(status_code=500, detail=str(e))
    except HTTPException as e:
        # Said before `finally` runs: with no error recorded, ending the
        # run marks it complete, and a failed one showed as finished.
        svc.pipeline.fail(str(e.detail))
        raise
    finally:
        svc._end_processing()


class TemplateRequest(BaseModel):
    template: str = "General"


@routes.post("/sessions/{session_id}/summarize")
async def summarize_session(session_id: str, req: TemplateRequest):
    _auto_export_to_client = srv()._auto_export_to_client
    _copilot_observations_blob = srv()._copilot_observations_blob
    _llm_call_with_retry = srv()._llm_call_with_retry
    _llm_notes = srv()._llm_notes
    _meeting_date = srv()._meeting_date
    _raise_if_finalizing = srv()._raise_if_finalizing
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.summarizer:
        raise HTTPException(status_code=400, detail=svc.no_ai())
    session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    _raise_if_finalizing(session)
    if not session.segments:
        raise HTTPException(status_code=400, detail="Session has no transcript")
    try:
        # Resolve the template name to its current prompt via the template
        # service. Users can edit default prompts or add their own, so we
        # can't bake a prompt into the summarizer anymore.
        prompt_text = await asyncio.to_thread(
            svc.template_svc.get_prompt, req.template)
        async def _summarize():
            return await svc.summarizer.summarize(
                session.full_transcript(),
                prompt=prompt_text,
                notes=_llm_notes(session),
                template_name=req.template,
                image_paths=srv()._session_images(session),
                copilot_observations=_copilot_observations_blob(session),
                meeting_date=_meeting_date(session),
            )
        result = await _llm_call_with_retry(_summarize, "summarize")
        session.summary = result
        session.template = req.template
        await asyncio.to_thread(srv()._save_after_work, session)
        try:
            await asyncio.to_thread(svc.export_svc.export_summary, session)
        except Exception:  # nosec B110 - best-effort export; a failed export must not fail summarize
            pass
        _auto_export_to_client(session, copy_audio=False)
        return {"ok": True, "summary": result}
    except Exception as e:
        logger.exception("Summarize failed")
        raise HTTPException(status_code=500, detail=str(e))


@routes.post("/sessions/{session_id}/action-items")
async def action_items(session_id: str):
    _run_extraction = srv()._run_extraction
    return await _run_extraction(
        session_id, "extract_action_items", "action_items",
        "export_action_items")


@routes.post("/sessions/{session_id}/requirements")
async def requirements(session_id: str):
    _run_extraction = srv()._run_extraction
    return await _run_extraction(
        session_id, "extract_requirements", "requirements",
        "export_requirements")


@routes.post("/sessions/{session_id}/decisions")
async def decisions(session_id: str):
    _run_extraction = srv()._run_extraction
    return await _run_extraction(
        session_id, "extract_decisions", "decisions", "export_decisions")


@routes.post("/sessions/{session_id}/structured")
async def structured(session_id: str):
    """Opt-in structured (re)extraction. The auto pipeline already does
    this for new sessions; this endpoint lets the UI backfill a legacy
    session on demand without a bulk, token-burning migration."""
    _extract_structured_and_save = srv()._extract_structured_and_save
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.summarizer:
        raise HTTPException(status_code=400, detail=svc.no_ai())
    try:
        counts = await _extract_structured_and_save(session_id)
        srv()._queue_hub_push(session_id)
        return {"ok": True, "counts": counts}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.exception("Structured extraction failed")
        raise HTTPException(status_code=500, detail=str(e))
