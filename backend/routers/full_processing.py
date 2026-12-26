"""
Full processing routes: one-shot transcribe-diarize-summarize-extract
pipeline for a session, and follow-up email drafts
(/sessions/{session_id}/process_full,
/sessions/{session_id}/follow_up_drafts).
"""

import asyncio
import os
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


class ProcessFullRequest(BaseModel):
    template: str = "General"
    follow_up_drafts: bool = False
    # Re-run every extractor even when the inputs are unchanged. The
    # skip is the default because it is almost always right; this is
    # the escape hatch for "I want it regenerated anyway".
    force: bool = False


@routes.post("/sessions/{session_id}/process_full")
async def process_full(session_id: str, req: ProcessFullRequest):
    """
    One-shot pipeline: transcribe + diarize + summary + action items +
    decisions + requirements. Used by auto_process_after_stop so SAs don't
    have to click four separate extract buttons per session.

    Each extraction is best-effort and wrapped in its own try — if Claude
    rate-limits or times out on one extraction, the others still run and
    the session is saved with partial results. The response lists which
    stages succeeded so the UI can show a toast with the exact state.
    """
    _PROCESSING_LOCK = srv()._PROCESSING_LOCK
    _auto_extract_commitments = srv()._auto_extract_commitments
    _auto_identify_and_save_speakers = srv()._auto_identify_and_save_speakers
    _copilot_observations_blob = srv()._copilot_observations_blob
    _export_after_processing = srv()._export_after_processing
    _failure_reason = srv()._failure_reason
    _llm_call_with_retry = srv()._llm_call_with_retry
    _llm_notes = srv()._llm_notes
    _make_catch_up = srv()._make_catch_up
    _make_slide_notes = srv()._make_slide_notes
    _meeting_date = srv()._meeting_date
    _raise_if_finalizing = srv()._raise_if_finalizing
    _resolve_copilot_followups = srv()._resolve_copilot_followups
    auto_merge_split_speakers = srv().auto_merge_split_speakers
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    # In-flight indicator for /recording/status — see the docstring
    # on Services._end_processing for why this MUST be released in a
    # `finally`, not just on the success path. process_full is also
    # the function the backend auto-process-after-stop path calls
    # (_auto_process_session -> process_full, with its own retry
    # loop), so this one indicator covers both the manual "Process
    # full" button and the automatic post-stop pipeline.
    svc._begin_processing()
    try:
        if not svc.settings or not svc.settings.is_configured:
            raise HTTPException(
                status_code=400,
                detail="API keys not configured. Open Settings → save tokens → retry.",
            )

        # The speech models are only for transcribing. A session that
        # already has a transcript (an imported Teams / Zoom transcript,
        # or a re-run of the extractions) must not wait on — or fail
        # with — a model load it never uses.
        _pre = await asyncio.to_thread(svc.session_svc.load_full, session_id)
        if _pre is None or not _pre.segments:
            await asyncio.to_thread(svc.ensure_models_loaded)

        stages: dict[str, str] = {}

        # 1. Transcribe + diarize (only if not already done). Serialized
        # under _PROCESSING_LOCK because this stage mutates the shared
        # RecordingService._session / svc.current_session — two overlapping
        # processings would otherwise cross-contaminate each other's
        # transcripts. Double-checked: re-load inside the lock so we don't
        # re-transcribe a session another job just finished while we waited.
        session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        _raise_if_finalizing(session)
        if not session.segments:
            async with _PROCESSING_LOCK:
                session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
                if not session:
                    raise HTTPException(status_code=404, detail="Session not found")
                _raise_if_finalizing(session)
                if not session.segments:
                    # DATA-LOSS FIX (2026-06-15): see the long-form comment in
                    # the manual /sessions/{id}/process handler. Pass session
                    # by parameter so a concurrent start_recording cannot
                    # alias recording_svc._session out from under us.
                    svc.current_session = session
                    try:
                        session = await svc.recording_svc.process_session(session)
                        try:
                            await _auto_identify_and_save_speakers(session)
                        except Exception as e:
                            logger.warning(f"auto speaker identification skipped: {e}")
                        # See the same call in process_session: one
                        # person diarized as two labels, collapsed once
                        # identification has supplied the evidence.
                        auto_merge_split_speakers(session)
                        await asyncio.to_thread(
                            srv()._save_after_work, session, transcribed=True)
                        stages["transcribe_diarize"] = "ok"
                    except Exception as e:
                        logger.exception("process_full: transcribe/diarize failed")
                        stages["transcribe_diarize"] = f"failed: {e}"
                        # Tell the stage model, or the activity centre
                        # paints this run green. This endpoint RETURNS
                        # ok:False rather than raising, so nothing
                        # downstream can infer the failure — and
                        # _end_processing's `finally` completes any run
                        # with no error recorded. v2.79.0 shipped the
                        # model and never called this.
                        svc.pipeline.fail(str(e))
                        return {"ok": False, "stages": stages}
                else:
                    stages["transcribe_diarize"] = "skipped (already processed)"
        else:
            stages["transcribe_diarize"] = "skipped (already processed)"

        # 2-6. Run the Claude extractions against ONE loaded session, then
        # save ONCE.
        #
        # The previous version ran five extractions via asyncio.gather where
        # each one independently did load_full -> setattr(one field) ->
        # save(whole session). Because they all loaded the same base
        # concurrently and each saved the entire object back, they CLOBBERED
        # each other — the last writer won and silently nulled the other
        # fields. Observed in the wild: summary/action_items/decisions/
        # requirements all came back null while only the structured records
        # survived (it saved last). Now the extractions only COMPUTE; we
        # apply every result to a single session object and write it once.
        from models.extraction import STRUCTURED_FIELDS, stamp_records

        session = await asyncio.to_thread(svc.session_svc.load_full, session_id)
        if not session or not session.segments:
            # No transcript to extract from (transcribe failed/empty).
            # Also a failed run: the meeting produced nothing usable,
            # and a green checkmark over an empty transcript is the
            # worst version of this defect — it tells the user to stop
            # looking.
            svc.pipeline.fail(
                "Processing produced no transcript for this recording.")
            return {"ok": False, "stages": stages}
        if svc.summarizer is None:
            # Every extraction needs it, and none would say why it
            # failed. The transcript is saved, and still goes where the
            # meeting's files go.
            _export_after_processing(session_id)
            raise HTTPException(status_code=400, detail=svc.no_ai())
        transcript = session.full_transcript()
        notes = _llm_notes(session)
        images = srv()._session_images(session)
        meeting_date = _meeting_date(session)

        async def _do_summary():
            prompt_text = await asyncio.to_thread(
                svc.template_svc.get_prompt, req.template)
            return await _llm_call_with_retry(
                lambda: svc.summarizer.summarize(
                    transcript, prompt=prompt_text, notes=notes,
                    template_name=req.template, image_paths=images,
                    copilot_observations=_copilot_observations_blob(session),
                    meeting_date=meeting_date),
                "summarize")

        async def _do_markdown(method_name):
            method = getattr(svc.summarizer, method_name)
            return await _llm_call_with_retry(
                lambda: method(transcript, notes=notes, image_paths=images,
                               meeting_date=meeting_date),
                method_name)

        async def _do_structured():
            parsed = await _llm_call_with_retry(
                lambda: svc.summarizer.extract_structured(
                    transcript, notes=notes, image_paths=images,
                    meeting_date=meeting_date),
                "extract_structured")
            created_at = session.started_at.isoformat() if session.started_at else ""
            return stamp_records(parsed, session.session_id, created_at)

        # NOTHING CHANGED SINCE THE LAST RUN -> DON'T PAY FOR IT AGAIN.
        #
        # Reprocessing re-ran all five extractors on every session
        # regardless of whether their inputs had moved. The August 2026
        # token export showed what that costs: the reprocessing days ran
        # 4-8x a normal day, nearly all of it regenerating byte-identical
        # text. The fingerprint covers transcript + notes + template +
        # EXTRACTOR_PROMPT_VERSION, so a prompt edit still forces a real
        # re-run — it just stops being the default for everything.
        from core.prompt_version import extraction_fingerprint

        fingerprint = extraction_fingerprint(
            transcript, notes, req.template, context=(
                await asyncio.to_thread(_template_text, svc, req.template),
                str(getattr(svc.summarizer, "_provider", "")),
                str(getattr(svc.summarizer, "_model", "")),
                *(os.path.basename(p) for p in images or ()),
            ))
        already = (getattr(session, "extraction_fingerprint", "") or "")
        if (already and already == fingerprint and not req.force
                and session.summary):
            stages["extract"] = "skipped (inputs unchanged since last run)"
            logger.info(
                "process_full: %s inputs unchanged — skipped 5 LLM calls",
                session_id)
            # The follow-up check is its own input: a meeting processed
            # before it existed still gets it, once.
            stages["copilot_followups"] = await _resolve_copilot_followups(
                session, transcript, notes)
            # Same for slide notes: made once for a meeting that has
            # slides and none yet; not re-made when nothing changed.
            stages["slide_notes"] = (
                await _make_slide_notes(session)
                if not getattr(session, "slide_notes", None)
                else "skipped (unchanged)")
            if (stages["copilot_followups"].startswith("ok")
                    or stages["slide_notes"].startswith("ok")):
                await asyncio.to_thread(srv()._save_after_work, session)
            # Still enqueue. Skipping the LLM calls means the ARTIFACTS
            # are unchanged, not that they reached the Designated
            # Folder: an export dropped after its retries, a folder that
            # was offline, or a client tag added since all leave the
            # session owing files it already has. Reprocessing is what
            # someone does when a meeting looks wrong, and this is the
            # branch that run lands on. The export rewrites the same
            # handful of small text files and never the audio, so a
            # redundant enqueue is cheap and idempotent.
            _export_after_processing(session_id)
            srv()._queue_hub_push(session_id)
            return {"ok": True, "stages": stages, "skipped": True}

        # THE FIRST CALL WARMS THE CACHE; THE REST READ IT.
        #
        # These five used to run in one gather. Prompt caching writes on
        # the first request and is only readable once that write lands,
        # so five concurrent calls all raced it and every one paid the
        # full input price — the cache would have reported 0 reads and
        # looked exactly like the bug it was meant to fix. Summary goes
        # first, alone; the other four then share its cached transcript.
        try:
            summary_r = await _do_summary()
        except Exception as e:  # noqa: BLE001
            # Every extraction here is best-effort: one failing must not
            # cancel the rest (see this function's docstring). Moving
            # summary out of the gather to warm the cache silently
            # dropped that guarantee, because a bare await propagates.
            # Captured to match exactly what return_exceptions=True did.
            summary_r = e
        ai_r, dec_r, req_r, struct_r = await asyncio.gather(
            _do_markdown("extract_action_items"),
            _do_markdown("extract_decisions"),
            _do_markdown("extract_requirements"),
            _do_structured(),
            return_exceptions=True,
        )

        def _apply(field: str, value, label: str):
            if isinstance(value, Exception):
                logger.warning(f"process_full: {label} failed: {value}")
                stages[label] = f"failed: {value}"
            else:
                setattr(session, field, value)
                stages[label] = "ok"

        _apply("summary", summary_r, "summary")
        if not isinstance(summary_r, Exception):
            session.template = req.template
        _apply("action_items", ai_r, "action_items")
        _apply("decisions", dec_r, "decisions")
        _apply("requirements", req_r, "requirements")
        if isinstance(struct_r, Exception):
            logger.warning(f"process_full: structured failed: {struct_r}")
            stages["structured"] = f"failed: {struct_r}"
        else:
            for key, (_cls, attr) in STRUCTURED_FIELDS.items():
                setattr(session, attr, struct_r.get(key, []))
            stages["structured"] = "ok"

        # Stamp the fingerprint only when the run genuinely succeeded.
        # A partial run (one extractor rate-limited, the rest fine) must
        # NOT record "these inputs are done" — that would make the next
        # reprocess skip the very session that still needs finishing,
        # and the skip would be indistinguishable from success.
        # After the extractors, so the transcript is read from cache.
        stages["copilot_followups"] = await _resolve_copilot_followups(
            session, transcript, notes)
        stages["slide_notes"] = await _make_slide_notes(session)
        # Imported meetings are the ones most likely to have been missed;
        # others get the brief on request (POST /sessions/{id}/catch-up).
        stages["catch_up"] = (
            await _make_catch_up(session, transcript, notes)
            if getattr(session, "imported_at", None)
            else "skipped (not imported)")

        if all(not isinstance(r, Exception)
               for r in (summary_r, ai_r, dec_r, req_r, struct_r)):
            session.extraction_fingerprint = fingerprint
        else:
            session.extraction_fingerprint = ""

        # A cache that silently isn't hitting looks exactly like no cache
        # at all — the August export's `cache_read = 0` was the only sign
        # anything was wrong, and nothing in the app was reporting it.
        # One line per run so the answer is in the log, not in a rebuild.
        try:
            cs = getattr(svc.summarizer, "cache_stats", None)
            if cs and cs.get("calls"):
                billed = (cs["write"] * 1.25 + cs["read"] * 0.1
                          + cs["uncached"])
                full = cs["read"] + cs["write"] + cs["uncached"]
                logger.info(
                    "process_full: prompt cache — %d calls, read=%d "
                    "write=%d uncached=%d (~%d%% of uncached input cost)",
                    cs["calls"], cs["read"], cs["write"], cs["uncached"],
                    round(billed / full * 100) if full else 100)
        except Exception as e:  # noqa: BLE001 — must never fail a run
            # Swallowed on purpose, but not silently: a bare `pass` here
            # would hide the accounting breaking, and the whole point of
            # this block is that a broken cache must not be invisible.
            logger.debug("process_full: cache accounting failed: %s", e)

        # Single write with every successful field applied.
        await asyncio.to_thread(srv()._save_after_work, session)
        srv()._queue_hub_push(session_id)

        # 6. Optional follow-up email drafts — only when requested explicitly.
        if req.follow_up_drafts:
            try:
                from services.follow_up_email import draft_follow_up_emails
                from services.follow_up_owners import ARTIFACT_COMPOSE_LINK
                result = await asyncio.to_thread(
                    draft_follow_up_emails, svc, session_id)
                # `state` distinguishes "no action items" from "action
                # items we could not read" from "all group-owned" — a
                # zero here used to be indistinguishable from all three.
                # `unaddressed` is the same idea one level on: a non-zero
                # count is not automatically a good outcome, because a
                # draft with no recipient cannot be sent.
                #
                # The noun comes from `artifact`, not from this line: a
                # compose link (calendar_source "extension" — no mail
                # client contacted, nothing written to any mailbox) is
                # not a draft, and this stage string is read back by a
                # human deciding whether to go looking in Outlook.
                noun = ("compose links"
                        if result.artifact == ARTIFACT_COMPOSE_LINK
                        else "drafts")
                stages["follow_up_drafts"] = (
                    f"ok ({result.created} {noun}, state={result.state}"
                    + (f", source={result.source}" if result.source else "")
                    + (f", unaddressed={result.unaddressed}"
                       if result.unaddressed else "")
                    + (f", unverified={result.unverified}"
                       if result.unverified else "")
                    + ")"
                )
            except Exception as e:
                logger.exception("process_full: follow_up_drafts failed")
                stages["follow_up_drafts"] = f"failed: {e}"

        # Auto-index for semantic search (mirrors what /process does for the
        # one-shot path). Fire-and-forget; missing semantic index never
        # blocks the user's main flow. Catches the auto_process_after_stop
        # path which previously skipped indexing entirely.
        if svc.search_svc:
            srv()._in_background(asyncio.to_thread(
                svc.search_svc.index_session, session_id))
        # Same for commitments — auto_process_after_stop now auto-mines
        # commitments too. Need a fresh session load because the local
        # `session` variable above may not reflect the latest extractions.
        if svc.commitments_svc:
            async def _do_commitments():
                try:
                    fresh = await asyncio.to_thread(
                        svc.session_svc.load_full, session_id)
                    if fresh:
                        await _auto_extract_commitments(fresh)
                except Exception as e:
                    logger.exception(f"process_full commitments failed: {e}")
            srv()._in_background(_do_commitments())

        # Keep the engagement register warm: a freshly processed session
        # has new structured records, so recompute its client's roll-up.
        # Fire-and-forget — a stale register never blocks processing.
        if svc.engagement_svc:
            async def _do_register():
                try:
                    fresh = await asyncio.to_thread(
                        svc.session_svc.load_full, session_id)
                    if fresh and (fresh.client or "").strip():
                        await asyncio.to_thread(
                            svc.engagement_svc.build_register,
                            fresh.client, fresh.project or "")
                except Exception as e:
                    logger.exception(f"process_full register refresh failed: {e}")
            srv()._in_background(_do_register())

        # Clear any prior auto-process failure badge — a successful run (manual
        # or auto retry) means the session is no longer in a failed state.
        try:
            fresh = await asyncio.to_thread(svc.session_svc.load_full, session_id)
            if fresh and fresh.processing_error:
                fresh.processing_error = None
                await asyncio.to_thread(srv()._save_after_work, fresh)
        except Exception as e:
            logger.warning(f"could not clear processing_error on {session_id}: {e}")

        # SYNC NOW, not on the next sweep.
        #
        # Five places enqueue an export — patch_session, bulk_tag,
        # process_session, _run_extraction, summarize_session — and this
        # function was not one of them. It is the one that matters:
        # auto-process-after-stop calls process_full, so the normal path
        # (stop a recording, let it process) produced every artifact and
        # told the export worker nothing. The files then reached the
        # Designated Folder only when reconciliation next noticed, up to
        # two minutes later.
        #
        # process_full exists because five independent extractions each
        # doing load → set one field → save clobbered each other. When
        # they were consolidated into one pass with one save, the
        # enqueue that lived on each individual endpoint did not come
        # with them.
        #
        # ONE enqueue, AFTER the save: the worker re-loads the session
        # from disk, so enqueueing earlier would copy the pre-save
        # contents and look like a partial sync.
        _export_after_processing(session_id)

        return {"ok": True, "stages": stages}
    except Exception as e:
        # ANY escape is a run that did not finish — an HTTPException
        # from a guard above, or something unforeseen. Without this the
        # `finally` reaches _end_processing with no error recorded, that
        # method completes the pipeline, and the activity centre paints
        # a green checkmark over a meeting that failed. Recorded here,
        # then re-raised unchanged: this reports, it does not handle.
        svc.pipeline.fail(_failure_reason(e))
        raise
    finally:
        svc._end_processing()


def _template_text(svc, name: str) -> str:
    """The template's prompt, to notice an edited one. "" when it can't be
    read: writing the summary then says so."""
    try:
        return svc.template_svc.get_prompt(name) or ""
    except Exception:  # noqa: BLE001
        return ""


class FollowUpDraftsRequest(BaseModel):
    # Optional override for the sender's tone / context
    tone: str = "friendly-professional"


@routes.post("/sessions/{session_id}/follow_up_drafts")
async def create_follow_up_drafts(session_id: str, req: FollowUpDraftsRequest):
    """Create per-attendee Outlook email drafts with their action items."""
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
    try:
        from services.follow_up_email import draft_follow_up_emails
        result = await asyncio.to_thread(
            draft_follow_up_emails, svc, session_id, tone=req.tone)
        # `state` + `message` let the UI say WHICH empty case happened.
        # `drafts_created == 0` used to be the only signal, so "we could
        # not parse the action items" was reported to the user as
        # "Claude didn't attribute any items to a specific person".
        return {"ok": True, **result.to_dict()}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.exception("Follow-up drafts failed")
        raise HTTPException(status_code=500, detail=str(e))
