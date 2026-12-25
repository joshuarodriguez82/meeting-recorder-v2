"""
Live recording: start, stop and status, the auto-record blocklist, the
live transcript, screenshots, notes, the recap and the in-call Co-Pilot
(/recording, /auto-record, /settings/live-copilot).
"""

import asyncio
import threading
from datetime import datetime
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel
from config.settings import Settings
from services.recording_service import RecordingInProgressError

from routers import RouteTable, srv

routes = RouteTable()


class StartRecordingRequest(BaseModel):
    mic_device_index: Optional[int] = None
    output_device_index: Optional[int] = None
    meeting_name: str = ""
    template: str = "General"
    client: str = ""
    project: str = ""
    # Provenance for `client`, set only by the calendar auto-record path
    # (see _resolve_client_for_meeting). Left None by the manual Start
    # button, where the user picked the client themselves and there is
    # nothing to explain. See Session.client_source.
    client_source: Optional[str] = None
    client_source_detail: Optional[str] = None
    attendees: list[str] = []
    # Who called the meeting, from the calendar invite's organiser
    # field. Sent by both calendar-driven start paths — the Record
    # tab's Use button and `_auto_record_start` — and left "" for an
    # ad-hoc recording. See Session.organizer for why this matters
    # more than it looks: for an extension-sourced calendar it is the
    # ONLY invite-derived name available, because `attendees` above is
    # always empty there.
    #
    # Optional with an empty default on purpose. A client that doesn't
    # send it (an older frontend, a script, the Start button on an
    # ad-hoc recording) starts a recording exactly as before.
    organizer: str = ""
    # ISO datetime when the meeting is scheduled to end, when this
    # recording was started from a calendar entry. Optional. Used by
    # the auto-stop watchdog to warn / stop after the meeting overruns
    # by the user-configured grace period.
    scheduled_end_iso: Optional[str] = None
    # Conference room mode: laptop sits in the middle of a room, mic
    # picks up everyone, no one is on speakers. We skip system-audio
    # loopback capture entirely (no double-recording = no echo possible
    # by construction) and tell the live transcriber that the mic is
    # capturing multiple in-room speakers rather than just "you". The
    # post-stop pyannote diarization pass is unchanged — it already
    # splits a single mic stream into SPEAKER_00, SPEAKER_01, … which
    # is exactly what we want here.
    conference_room_mode: bool = False


class RecordingStatus(BaseModel):
    is_recording: bool
    session_id: Optional[str] = None
    started_at: Optional[str] = None
    duration_s: int = 0
    models_ready: bool = False
    models_loading: bool = False
    models_error: Optional[str] = None
    # Latest status from the recording/processing pipeline. Updated as
    # each stage progresses (e.g. "Transcribing…", "Identifying
    # speakers…") so the UI can show progress during the long POST
    # /sessions/{id}/process call. Empty string when idle.
    #
    # NOTE: this is a write-once mailbox that is never cleared (see
    # Services.current_status) — a terminal message like "Processing
    # complete." stays here indefinitely after work finishes. The
    # frontend must NOT infer "still busy" from this being non-empty;
    # use `is_processing` below for that. This field is display text
    # only.
    current_status: str = ""
    # True while the backend is genuinely doing pipeline work — transcribe
    # /diarize, LLM extraction, or finalizing a just-stopped recording.
    # This is the real busy signal `current_status` was being
    # (incorrectly) used as a proxy for; see Services._begin_processing /
    # _end_processing. Defaulted to False so an older frontend (which
    # doesn't know this field exists) degrades gracefully, and a newer
    # frontend against an older backend that omits it also degrades
    # gracefully (optional on the TS side too).
    is_processing: bool = False
    # Structured view of the same pipeline `current_status` renders as
    # one line: an ordered stage list with per-stage state, the running
    # stage, a percentage, and any error. Added because a single string
    # cannot answer "which stage?" or "how much is left?", so the UI had
    # to guess — and because two labels welded into one string is what
    # produced the "Transcription completeIdentifying s…" screenshot.
    # See services/pipeline_progress.py for the shape; a default is
    # supplied so an older frontend, or a newer one against a backend
    # that predates this, degrades to `current_status` cleanly.
    pipeline: dict = {}
    # Auto-stop / dead-air watchdog warnings, one per active condition.
    # Each entry is a small dict the frontend renders as a banner +
    # native notification. Codes are stable so the frontend can dedupe
    # (only fire one notification per code per recording session).
    #   {"code": "dead_air"|"meeting_overdue"|"hard_cap_warn"|"auto_stopped",
    #    "message": "...",
    #    "since_seconds": int}
    warnings: list[dict] = []
    # When the running recording was kicked off by AutoRecordService
    # (and not the user clicking Start), this is the meeting subject;
    # the frontend uses it for the "Auto-recording: <subject>" toast +
    # native notification + the persistent recording-badge label.
    auto_record_subject: Optional[str] = None
    # Set on a tick where AutoRecordService had to skip a meeting it
    # would have recorded (e.g. no saved mic device). One-shot cue for
    # the frontend to surface so the user isn't left wondering why
    # nothing recorded. Backend clears it after one read.
    auto_record_skip_reason: Optional[str] = None
    # ── Capture-confidence meters ────────────────────────────────────
    # Live mic / system-audio level + liveness, from RecordingService.
    # get_capture_levels(). All optional/defaulted so an older frontend
    # against a newer backend (missing fields ignored) and a newer
    # frontend against an older backend (fields default to a benign
    # "nothing to report" shape) both degrade gracefully — see AGENTS.md
    # "Diagnose with data, not guesses" for why this feature exists:
    # capture failures were previously invisible until the next day.
    mic_level: float = 0.0
    system_level: float = 0.0
    mic_state: Optional[str] = None
    system_state: Optional[str] = None
    capture_warning: Optional[str] = None
    # Stable identity for capture_warning — see core/capture_health.py.
    # The UI notifies once per code per recording, not once per poll.
    capture_warning_code: Optional[str] = None


@routes.get("/recording/status", response_model=RecordingStatus)
async def recording_status():
    _maybe_auto_process = srv()._maybe_auto_process
    _stop_recording_sync = srv()._stop_recording_sync
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    rec = svc.recording_svc
    is_rec = rec is not None and rec.is_recording
    session_id = rec.current_session.session_id if is_rec and rec.current_session else None
    duration_s = 0
    started_iso = None
    if is_rec and svc.record_started_at:
        duration_s = int((datetime.now() - svc.record_started_at).total_seconds())
        started_iso = svc.record_started_at.isoformat()

    # Tick the auto-stop watchdog here too — duplicate of the timer
    # in _watchdog_loop, kept on the status path so the UI sees the
    # most-recent warnings list on every poll. The timer is the
    # authoritative driver (it fires regardless of whether anyone's
    # polling); this handler's tick is a freshness optimization.
    # If the watchdog says we should stop, do it BEFORE returning the
    # status so the UI sees is_recording=False on the same tick.
    warnings: list[dict] = []
    if is_rec and rec is not None:
        try:
            decision = await asyncio.to_thread(rec.watchdog_tick)
            warnings = decision.get("warnings", []) or []
            if decision.get("should_auto_stop"):
                logger.info(
                    f"Watchdog auto-stopping recording: "
                    f"{decision.get('reason', '?')}")
                # Trigger the same path the user's Stop button uses so
                # the audio file finalises cleanly. Off-loop because
                # stop_recording does I/O.
                try:
                    session = await asyncio.to_thread(
                        _stop_recording_sync, decision.get("session_id"))
                    # Same backend-owned auto-process as every other stop
                    # path. Idempotent per session, so if the timer-driven
                    # watchdog already fired for this session this is a
                    # no-op.
                    _maybe_auto_process(session)
                except Exception as e:
                    logger.exception(
                        f"Watchdog auto-stop raised: {e}")
                # Re-read recording state so the response reflects the
                # auto-stop that just happened.
                is_rec = rec is not None and rec.is_recording
                if not is_rec:
                    svc.record_started_at = None
        except Exception as e:
            logger.exception(f"Watchdog tick failed: {e}")

    # One-shot skip-reason: read + clear so the frontend only sees it
    # once and we never spam-notify on every status poll.
    skip_reason = svc.auto_record_skip_reason
    svc.auto_record_skip_reason = None

    # Capture-confidence snapshot — cheap attribute reads, no I/O. Only
    # meaningful while actually recording; defaults otherwise so the
    # frontend's "not recording" state never shows a stale meter.
    levels: dict = {}
    if is_rec and rec is not None:
        try:
            levels = await asyncio.to_thread(rec.get_capture_levels)
        except Exception as e:
            logger.exception(f"get_capture_levels failed: {e}")
            levels = {}

    return RecordingStatus(
        is_recording=is_rec,
        session_id=session_id,
        started_at=started_iso,
        duration_s=duration_s,
        models_ready=svc.models_ready,
        models_loading=svc.models_loading,
        models_error=svc.models_error,
        current_status=svc.current_status,
        pipeline=svc.pipeline.payload(),
        is_processing=svc.is_processing,
        warnings=warnings,
        auto_record_subject=(svc.auto_record_subject if is_rec else None),
        auto_record_skip_reason=skip_reason,
        mic_level=levels.get("mic_level", 0.0),
        system_level=levels.get("system_level", 0.0),
        mic_state=levels.get("mic_state"),
        system_state=levels.get("system_state"),
        capture_warning=levels.get("capture_warning"),
        capture_warning_code=levels.get("capture_warning_code"),
    )


@routes.post("/recording/start")
async def start_recording(req: StartRecordingRequest):
    _name_for_input_index = srv()._name_for_input_index
    _name_for_output_index = srv()._name_for_output_index
    _start_recording_sync = srv()._start_recording_sync
    _write_last_devices = srv()._write_last_devices
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.recording_svc:
        raise HTTPException(status_code=500, detail="Recording service not initialized")
    if svc.recording_svc.is_recording:
        raise HTTPException(status_code=409, detail="Already recording")
    # Pre-warm AI models so live transcription has Whisper ready when the
    # first 15-second window completes (~15s into the recording). Without
    # this the first window sits waiting 5-10s for the cold model load
    # before any text appears, which feels like the live preview is
    # broken. The load runs in a thread; recording starts immediately.
    # ONLY when live transcription is on — recording never requires
    # models; with the preview off there is nothing to warm, and a
    # crashing model load must not be able to touch a recording.
    if (svc.settings and svc.settings.is_configured
            and svc.settings.live_transcription_enabled
            and not svc.models_ready and not svc.models_loading):
        threading.Thread(target=svc.ensure_models_loaded, daemon=True).start()
    try:
        # start_recording can take a couple seconds opening audio streams —
        # run off the event loop so /recording/status stays responsive
        session = await asyncio.to_thread(_start_recording_sync, req)
        # Manual start — wipe any leftover auto-record state and
        # persist the chosen devices BY NAME so calendar auto-record
        # uses the same ones (indices shift across reboots / re-plugs).
        svc.auto_record_subject = None
        svc.auto_record_skip_reason = None
        try:
            mic_name = _name_for_input_index(req.mic_device_index)
            out_name = ("" if req.conference_room_mode
                        else _name_for_output_index(req.output_device_index))
            _write_last_devices(mic_name, out_name)
        except Exception as e:
            logger.warning(f"could not persist last devices: {e}")
        return {"session_id": session.session_id}
    except RecordingInProgressError as e:
        # Lost a race with another start (a double click, or the calendar
        # auto-recorder). Same answer as the check above.
        raise HTTPException(status_code=409, detail="Already recording") from e
    except Exception as e:
        logger.exception("Start recording failed")
        raise HTTPException(status_code=500, detail=str(e))


@routes.get("/recording/auto-status")
async def recording_auto_status():
    """Lightweight status feed for the auto-record toggle on the main
    page. Returns whether the loop is currently running and, when on,
    the next qualifying calendar event (so the UI can render
    'Auto-record on — next: <subject> at <time>')."""
    svc = srv().svc
    svc.load_settings()
    running = bool(svc.auto_record_svc and svc.auto_record_svc.running)
    next_event = svc.auto_record_svc.next_event if svc.auto_record_svc else None
    return {
        "enabled": bool(svc.settings and svc.settings.auto_record_enabled),
        "running": running,
        "next_event": next_event,
    }


class BlocklistRequest(BaseModel):
    subject: str


@routes.get("/auto-record/blocklist")
async def get_auto_record_blocklist():
    """Subjects + patterns the user flagged 'never auto-record'. Exact
    entries are matched case/whitespace-insensitively by subject; patterns
    are matched as case-insensitive substrings anywhere in the subject
    so a recurring 'Cancelled: …' prefix can be caught with one pattern."""
    svc = srv().svc
    if not svc.auto_record_blocklist_svc:
        return {"subjects": [], "patterns": []}
    subjects = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_all)
    patterns = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_patterns)
    return {"subjects": subjects, "patterns": patterns}


@routes.post("/auto-record/blocklist")
async def add_auto_record_blocklist(req: BlocklistRequest):
    svc = srv().svc
    if not svc.auto_record_blocklist_svc:
        raise HTTPException(status_code=503,
                            detail="Blocklist service not initialized")
    subject = (req.subject or "").strip()
    if not subject:
        raise HTTPException(status_code=400, detail="subject is required")
    await asyncio.to_thread(svc.auto_record_blocklist_svc.add, subject)
    subjects = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_all)
    patterns = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_patterns)
    return {"ok": True, "subjects": subjects, "patterns": patterns}


@routes.delete("/auto-record/blocklist")
async def remove_auto_record_blocklist(req: BlocklistRequest):
    svc = srv().svc
    if not svc.auto_record_blocklist_svc:
        raise HTTPException(status_code=503,
                            detail="Blocklist service not initialized")
    await asyncio.to_thread(
        svc.auto_record_blocklist_svc.remove, (req.subject or "").strip())
    subjects = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_all)
    patterns = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_patterns)
    return {"ok": True, "subjects": subjects, "patterns": patterns}


@routes.post("/auto-record/blocklist/patterns")
async def add_auto_record_blocklist_pattern(req: BlocklistRequest):
    """Add a case-insensitive substring pattern. Any meeting whose
    subject contains the pattern anywhere will be skipped — e.g. the
    pattern 'canceled' blocks 'Canceled: Weekly Sync' and
    'Project X (Canceled)' alike."""
    svc = srv().svc
    if not svc.auto_record_blocklist_svc:
        raise HTTPException(status_code=503,
                            detail="Blocklist service not initialized")
    pattern = (req.subject or "").strip()
    if not pattern:
        raise HTTPException(status_code=400, detail="pattern is required")
    await asyncio.to_thread(svc.auto_record_blocklist_svc.add_pattern, pattern)
    subjects = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_all)
    patterns = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_patterns)
    return {"ok": True, "subjects": subjects, "patterns": patterns}


@routes.delete("/auto-record/blocklist/patterns")
async def remove_auto_record_blocklist_pattern(req: BlocklistRequest):
    svc = srv().svc
    if not svc.auto_record_blocklist_svc:
        raise HTTPException(status_code=503,
                            detail="Blocklist service not initialized")
    await asyncio.to_thread(
        svc.auto_record_blocklist_svc.remove_pattern,
        (req.subject or "").strip())
    subjects = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_all)
    patterns = await asyncio.to_thread(svc.auto_record_blocklist_svc.list_patterns)
    return {"ok": True, "subjects": subjects, "patterns": patterns}


@routes.get("/recording/screenshot/dir")
async def get_screenshot_dir():
    """Where the Tauri shell should write a screenshot for the active
    recording. The actual screen capture happens in the Rust layer
    (macOS attributes Screen Recording permission to the signed app
    bundle, not the Python child), so Python only owns the destination
    path + session bookkeeping."""
    svc = srv().svc
    if not svc.recording_svc or not svc.recording_svc.is_recording:
        raise HTTPException(status_code=409, detail="Not recording")
    d = await asyncio.to_thread(svc.recording_svc.screenshot_dir)
    if d is None:
        raise HTTPException(status_code=409, detail="No active session")
    sess = svc.recording_svc.current_session
    return {"dir": str(d), "session_id": sess.session_id if sess else None}


class ScreenshotRequest(BaseModel):
    path: str


@routes.post("/recording/screenshot")
async def attach_screenshot(req: ScreenshotRequest):
    """Register a screenshot the shell just captured against the active
    session. Fed to the summarizer as visual context once the session is
    processed.

    Also mirrors the updated screenshot list to disk immediately
    (best-effort) rather than waiting for stop/process. Field reports of
    the backend dying mid-recording showed this was silent data loss:
    the PNG sat on disk but nothing on disk linked it to the session, so
    a crash between "screenshot taken" and "recording stopped cleanly"
    orphaned it. The in-memory list on recording_svc stays authoritative
    for the running session either way — this write is purely a
    crash-resilience mirror, so a failure here must never fail the
    attach or interrupt the recording."""
    logger = srv().logger
    svc = srv().svc
    if not svc.recording_svc or not svc.recording_svc.is_recording:
        raise HTTPException(status_code=409, detail="Not recording")
    ok = await asyncio.to_thread(
        svc.recording_svc.add_screenshot, (req.path or "").strip())
    if not ok:
        raise HTTPException(
            status_code=400,
            detail="Screenshot file not found or no active session")
    sess = svc.recording_svc.current_session
    count = len(sess.screenshots) if sess else 0
    if sess is not None:
        try:
            await asyncio.to_thread(svc.session_svc.save, sess)
        except Exception as e:
            logger.warning(
                "Could not persist screenshot attach for session "
                "%s (will still be saved on stop): %s",
                sess.session_id, e)
    return {"ok": True, "count": count}


@routes.get("/recording/screenshots/{index}")
async def get_active_recording_screenshot(index: int):
    """Serve one screenshot from the ACTIVE, in-memory recording.

    Unlike /sessions/{id}/screenshots/{index}, this doesn't depend on
    the session having reached disk yet — before the persistence added
    to attach_screenshot() above, screenshots only landed in the session
    JSON on stop/process, so the live thumbnail strip in the Record view
    would 404 for the whole recording. Reading straight off
    recording_svc.current_session (the same object attach_screenshot
    appends to) means a screenshot is servable moments after capture.
    There's only ever one active recording, so no session id in the URL.

    Same containment story as the historical endpoint: a screenshot path
    is not fully trusted input, so it still goes through
    _resolve_within_scan_roots() rather than being served directly."""
    _resolve_within_scan_roots = srv()._resolve_within_scan_roots
    logger = srv().logger
    svc = srv().svc
    from fastapi.responses import FileResponse
    if not svc.recording_svc or not svc.recording_svc.is_recording:
        raise HTTPException(status_code=404, detail="No active recording")
    sess = svc.recording_svc.current_session
    if sess is None:
        raise HTTPException(status_code=404, detail="No active recording")
    shots = list(sess.screenshots or [])
    if index < 0 or index >= len(shots):
        raise HTTPException(status_code=404, detail="Screenshot not found")
    raw_path = shots[index]
    resolved = _resolve_within_scan_roots(raw_path)
    if resolved is None:
        logger.warning(
            "Refusing to serve live screenshot for session %s: %r is "
            "outside the configured recordings/archive roots",
            sess.session_id, raw_path)
        raise HTTPException(status_code=404, detail="Screenshot not found")
    if not resolved.is_file():
        raise HTTPException(status_code=404,
                            detail="Screenshot file missing on disk")
    media = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".webp": "image/webp",
    }.get(resolved.suffix.lower(), "application/octet-stream")
    return FileResponse(str(resolved), media_type=media, filename=resolved.name)


@routes.get("/recording/transcript/stream")
async def stream_live_transcript():
    """Server-Sent Events endpoint for live transcription segments.

    Frontend opens an EventSource as soon as recording starts; segments
    arrive as `data: {json}\\n\\n` lines. A `done` event fires when the
    recording stops (or on a backend error) so the client closes the
    connection cleanly.

    Quirks worth knowing:
      - The route is only useful while a recording is active. Hitting
        it any other time returns 409, not 404, so the frontend can
        distinguish "wrong URL" from "no recording right now".
      - Heartbeat events go out every 5 seconds even when no transcript
        is happening, so proxies / browsers don't kill an idle stream
        and the frontend can detect a broken connection.
    """
    svc = srv().svc
    from fastapi.responses import StreamingResponse
    from core.live_transcriber import serialize_segment_sse

    if not svc.recording_svc or not svc.recording_svc.live_transcriber:
        raise HTTPException(status_code=409,
                            detail="No live transcription is active.")
    transcriber = svc.recording_svc.live_transcriber
    if not transcriber.is_running:
        raise HTTPException(status_code=409,
                            detail="No live transcription is active.")

    q = transcriber.subscribe()

    async def event_stream():
        try:
            # SSE comment line on connect — tells curl/browsers the stream
            # opened successfully without committing to a data event yet.
            yield ": connected\n\n"
            while True:
                try:
                    item = await asyncio.to_thread(q.get, True, 5.0)
                except Exception:
                    # Queue.Empty after the 5s timeout — emit a heartbeat
                    # comment so the connection stays warm.
                    yield ": heartbeat\n\n"
                    continue
                if item is None:
                    # Recording stopped — flush a done event and exit.
                    yield "event: done\ndata: \n\n"
                    return
                yield serialize_segment_sse(item)
        finally:
            transcriber.unsubscribe(q)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@routes.post("/recording/copilot/tick")
async def copilot_tick():
    """Run a Co-Pilot tick now ("Refresh"). The runner also ticks on
    its own schedule; this just doesn't wait for it. Returns the tick's
    bullets plus the whole board."""
    _copilot_precheck = srv()._copilot_precheck
    _copilot_runner = srv()._copilot_runner
    _copilot_precheck()
    payload = await _copilot_runner.tick(hot=False)
    if payload is None:
        raise HTTPException(status_code=409, detail="No recording is active.")
    return payload


@routes.post("/recording/copilot/hot-tick")
async def copilot_hot_tick():
    """The short-window tick, on demand. Kept for older panels; the
    runner fires hot ticks itself when a hot interval is set."""
    _copilot_precheck = srv()._copilot_precheck
    _copilot_runner = srv()._copilot_runner
    _copilot_precheck()
    payload = await _copilot_runner.tick(hot=True)
    if payload is None:
        raise HTTPException(status_code=409, detail="No recording is active.")
    return payload


@routes.get("/recording/copilot/state")
async def copilot_state():
    """The board, the schedule and the last error — everything the
    panel shows. Cheap: no model call."""
    _copilot_runner = srv()._copilot_runner
    svc = srv().svc
    svc.load_settings()
    return _copilot_runner.state()


class CoPilotItemRequest(BaseModel):
    status: str


@routes.post("/recording/copilot/items/{item_id}")
async def copilot_set_item(item_id: str, req: CoPilotItemRequest):
    """Mark a board item done (asked / handled), dismissed (not useful,
    and the model is told to stop suggesting it), saved, or open."""
    _copilot_runner = srv()._copilot_runner
    try:
        item = _copilot_runner.set_item_status(item_id, req.status)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except KeyError:
        raise HTTPException(status_code=404, detail="No such Co-Pilot item.")
    from dataclasses import asdict
    return asdict(item)


class CoPilotPauseRequest(BaseModel):
    paused: bool


@routes.post("/recording/copilot/pause")
async def copilot_pause(req: CoPilotPauseRequest):
    _copilot_runner = srv()._copilot_runner
    _copilot_runner.paused = bool(req.paused)
    return {"paused": _copilot_runner.paused}


class CoPilotAskRequest(BaseModel):
    question: str


@routes.post("/recording/copilot/ask")
async def copilot_ask(req: CoPilotAskRequest):
    """Answer a question about the call in progress, from the live
    transcript and the meeting's details."""
    _copilot_precheck = srv()._copilot_precheck
    logger = srv().logger
    svc = srv().svc
    _copilot_precheck()
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question is required")
    if len(question) > 1000:
        raise HTTPException(status_code=400, detail="question is too long")
    from core.copilot_context import meeting_context
    rec = svc.recording_svc
    session = rec.current_session
    segments = rec.live_transcriber.recent_segments(last_seconds=3600.0)
    coach = svc.live_summarizer or svc.summarizer
    hub_ctx = ""
    hub_svc = getattr(svc, "hub_push_svc", None)
    if hub_svc and session is not None:
        hub_ctx = await asyncio.to_thread(
            hub_svc.pull_project_context,
            getattr(session, "client", "") or "",
            getattr(session, "project", "") or "",
            query=question,
        )
    try:
        answer = await coach.answer_question(
            question, segments,
            meeting_context=meeting_context(session, hub_context=hub_ctx),
            custom_context=getattr(svc.settings, "copilot_custom_context",
                                   "") or "")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Co-Pilot ask failed: {type(e).__name__}: {e}")
        raise HTTPException(
            status_code=502,
            detail="The Co-Pilot model didn't answer — try again.")
    entry = {"question": question, "answer": answer,
             "asked_at": datetime.now().isoformat(timespec="seconds")}
    if session is not None:
        session.copilot_qa.append(entry)
    return entry


@routes.post("/settings/live-copilot")
async def set_live_copilot_enabled(payload: dict):
    """Lightweight setter for `live_copilot_enabled` only.

    The full POST /settings refuses while a recording is in progress
    because it rebuilds RecordingService — orphaning the active capture
    threads. This endpoint flips just the co-pilot flag, so the user can
    toggle the panel mid-call from the recording bar without stopping.
    Persists to config.env so the choice survives a restart.
    """
    svc = srv().svc
    import dataclasses
    enabled = bool(payload.get("enabled", False))
    s = svc.load_settings()
    Settings.save_to_env(
        anthropic_api_key=s.anthropic_api_key,
        hf_token=s.hf_token,
        whisper_model=s.whisper_model,
        whisper_language=s.whisper_language,
        max_speakers=s.max_speakers,
        recordings_dir=s.recordings_dir,
        email_to=s.email_to,
        claude_model=s.claude_model,
        notify_minutes_before=s.notify_minutes_before,
        auto_process_after_stop=s.auto_process_after_stop,
        launch_on_startup=s.launch_on_startup,
        auto_follow_up_email=s.auto_follow_up_email,
        retention_enabled=s.retention_enabled,
        auto_index_knowledge=s.auto_index_knowledge,
        auto_index_interval_minutes=s.auto_index_interval_minutes,
        retention_processed_days=s.retention_processed_days,
        retention_unprocessed_days=s.retention_unprocessed_days,
        ai_provider=s.ai_provider,
        openai_api_key=s.openai_api_key,
        openai_base_url=s.openai_base_url,
        live_transcription_enabled=s.live_transcription_enabled,
        auto_screenshot_interval_minutes=s.auto_screenshot_interval_minutes,
        silence_warn_min=s.silence_warn_min,
        silence_stop_min=s.silence_stop_min,
        overrun_warn_min=s.overrun_warn_min,
        overrun_stop_min=s.overrun_stop_min,
        hard_cap_hours=s.hard_cap_hours,
        auto_record_enabled=s.auto_record_enabled,
        live_copilot_enabled=enabled,
        live_ai_provider=s.live_ai_provider,
        live_claude_model=s.live_claude_model,
        live_openai_api_key=s.live_openai_api_key,
        live_openai_base_url=s.live_openai_base_url,
        live_anthropic_api_key=s.live_anthropic_api_key,
        live_copilot_mode=s.live_copilot_mode,
        live_copilot_meeting_type=s.live_copilot_meeting_type,
        live_copilot_wide_interval_sec=s.live_copilot_wide_interval_sec,
        live_copilot_hot_interval_sec=s.live_copilot_hot_interval_sec,
        copilot_custom_context=s.copilot_custom_context,
        today_view_enabled=s.today_view_enabled,
        auto_prep_brief_enabled=s.auto_prep_brief_enabled,
        auto_prep_brief_lead_min=s.auto_prep_brief_lead_min,
        cloud_mirror_dir=s.cloud_mirror_dir,
        session_archive_dir=s.session_archive_dir,
        live_vad_enabled=s.live_vad_enabled,
        live_speaker_split_enabled=s.live_speaker_split_enabled,
        diarization_device=s.diarization_device,
        audio_mix_format_lookup_enabled=s.audio_mix_format_lookup_enabled,
        echo_cancellation_enabled=s.echo_cancellation_enabled,
        session_index_enabled=s.session_index_enabled,
        channel_attribution_enabled=s.channel_attribution_enabled,
        calendar_source=s.calendar_source,
    )
    # Update the cached Settings in-place so the change is visible
    # immediately, without going through load_settings() which would
    # rebuild RecordingService and orphan the active capture.
    svc.settings = dataclasses.replace(s, live_copilot_enabled=enabled)
    return {"live_copilot_enabled": enabled}


@routes.get("/recording/transcript/history")
async def get_transcript_history():
    """Return every live-transcript segment captured during the current
    recording so the UI's transcript panel can rehydrate after a tab
    switch / page reload. Without this, the panel resets to empty and
    only catches segments published from that moment forward, even
    though the backend still has the full history in memory.

    Returns 409 when no recording is active — same shape as the SSE
    stream endpoint so the client can distinguish "no recording" from
    "empty history."""
    svc = srv().svc
    if not svc.recording_svc or not svc.recording_svc.is_recording:
        raise HTTPException(status_code=409, detail="No recording active.")
    transcriber = svc.recording_svc.live_transcriber
    if transcriber is None or not transcriber.is_running:
        return {"segments": []}
    return {"segments": transcriber.all_segments()}


@routes.get("/recording/copilot/history")
async def get_copilot_history():
    """Return all Co-Pilot ticks persisted on the active session so the
    panel can rehydrate after a page reload mid-recording (otherwise the
    bullets vanish until the next 45s tick fires)."""
    svc = srv().svc
    if not svc.recording_svc or not svc.recording_svc.is_recording:
        return {"ticks": []}
    sess = svc.recording_svc.current_session
    if sess is None:
        return {"ticks": []}
    return {"ticks": list(sess.copilot_ticks)}


class CoPilotSaveRequest(BaseModel):
    """One co-pilot tick bullet the user wants persisted onto the
    active session as a real artifact (not just a render-cache item).

    kind: "follow_up" -> appended to session.action_items as a `- [ ]`
                         markdown line, so post-processing surfaces it
                         in the Follow-ups tab alongside everything
                         else extracted from the transcript.
          "decision"  -> appended to session.decisions as a `###` heading
                         followed by the bullet text. Post-processing
                         picks it up in the Decisions tab.
          "note"      -> appended to session.notes as a free-form line.
                         Notes never get LLM-extracted; this lets the
                         user pin the suggestion as a personal reminder.
    text: the bullet content itself.
    """
    kind: str
    text: str


@routes.post("/recording/copilot/save")
async def save_copilot_suggestion(req: CoPilotSaveRequest):
    """Append a co-pilot tick suggestion as a real artifact on the
    active session. Idempotent: if the exact text is already present
    in the target field, we no-op rather than double-write."""
    svc = srv().svc
    if not svc.recording_svc or not svc.recording_svc.is_recording:
        raise HTTPException(status_code=409, detail="No recording active.")
    sess = svc.recording_svc.current_session
    if sess is None:
        raise HTTPException(status_code=409, detail="No active session.")

    text = (req.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="text is required")

    kind = (req.kind or "").strip().lower()

    def _append_if_missing(current: str, new_block: str) -> str:
        """Append new_block to current iff the trimmed payload isn't
        already present anywhere in current. Keeps a blank line between
        existing content and the new addition for markdown readability."""
        if current and text in current:
            return current
        if not current:
            return new_block
        sep = "\n\n" if not current.endswith("\n\n") else ""
        return f"{current}{sep}{new_block}"

    if kind == "follow_up":
        line = f"- [ ] {text}"
        sess.action_items = _append_if_missing(sess.action_items or "", line)
    elif kind == "decision":
        block = f"### Decision\n{text}"
        sess.decisions = _append_if_missing(sess.decisions or "", block)
    elif kind == "note":
        line = f"• {text}"
        sess.notes = _append_if_missing(sess.notes or "", line)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"kind must be one of follow_up/decision/note (got {req.kind!r})")

    # We persist in-memory only here — the session JSON gets written
    # on stop_recording / process_session, same as copilot_ticks.append
    # in the tick endpoint. Saving N times mid-call has zero I/O cost.
    return {"ok": True, "kind": kind}


@routes.post("/recording/recap")
async def recording_recap():
    """Recap of the call so far from EVERY line the live transcript has
    published, by the live model (the main one if no separate live model
    is set). The newest recap replaces the last; it is kept on the
    session, so it is still there after the call."""
    _active_recording_session = srv()._active_recording_session
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    session = _active_recording_session()
    transcriber = svc.recording_svc.live_transcriber
    if transcriber is None or not transcriber.is_running:
        raise HTTPException(
            status_code=409,
            detail="Live transcription is off for this recording — Recap "
                   "reads the live transcript. Turn it on in Settings for "
                   "your next call.")
    model = svc.live_summarizer or svc.summarizer
    if model is None:
        raise HTTPException(
            status_code=503,
            detail="No AI model is set up — add one in Settings → AI Models.")
    segments = transcriber.all_segments()
    if not any((s.get("text") or "").strip() for s in segments):
        raise HTTPException(
            status_code=409,
            detail="Nothing has been transcribed yet — try again once "
                   "people have started talking.")
    from core.copilot_context import meeting_context
    try:
        recap = await model.live_recap(
            segments,
            meeting_context=meeting_context(session),
            notes=session.notes or "")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Recap failed: {type(e).__name__}: {e}")
        raise HTTPException(
            status_code=502,
            detail="The AI model didn't return a recap — try again.")
    if not recap:
        raise HTTPException(
            status_code=502,
            detail="The AI model returned an empty recap — try again.")
    entry = {
        "recap": recap,
        "as_of_s": round(max(float(s.get("end") or 0.0) for s in segments), 1),
        "lines": len(segments),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    session.live_recap = entry
    logger.info(f"Recap for {session.session_id}: {len(segments)} live "
                f"lines up to {entry['as_of_s']:.0f}s")
    return entry


@routes.get("/recording/recap")
async def recording_recap_latest():
    """The newest recap for the recording in progress, or {}."""
    _active_recording_session = srv()._active_recording_session
    session = _active_recording_session()
    return dict(session.live_recap or {})


class RecordingNotesRequest(BaseModel):
    #: The whole notes text as the user now has it.
    notes: str
    #: The notes text the client last loaded or saved. Co-Pilot's "Save
    #: to my notes" appends on the server mid-call; text appended since
    #: `base` is kept after the user's version instead of being wiped by
    #: their next keystroke.
    base: Optional[str] = None


@routes.get("/recording/notes")
async def recording_notes():
    _active_recording_session = srv()._active_recording_session
    session = _active_recording_session()
    return {"notes": session.notes or ""}


@routes.put("/recording/notes")
async def save_recording_notes(req: RecordingNotesRequest):
    """Notes typed during the call, onto the recording's session — the
    same Notes the session shows afterwards and the summary reads."""
    _active_recording_session = srv()._active_recording_session
    merge_recording_notes = srv().merge_recording_notes
    if len(req.notes or "") > 200_000:
        raise HTTPException(status_code=400, detail="Notes are too long.")
    session = _active_recording_session()
    session.notes = merge_recording_notes(session.notes, req.base, req.notes)
    return {"notes": session.notes}


@routes.post("/recording/stop")
async def stop_recording():
    _maybe_auto_process = srv()._maybe_auto_process
    _stop_recording_sync = srv()._stop_recording_sync
    logger = srv().logger
    svc = srv().svc
    svc.load_settings()
    if not svc.recording_svc or not svc.recording_svc.is_recording:
        raise HTTPException(status_code=409, detail="Not recording")
    try:
        # stop_recording closes streams, re-reads WAV, resamples, mixes
        # loopback audio, and saves the final file. Can take 10-30s for
        # long meetings. Must run off the event loop or polling from the
        # frontend gets blocked and fetch() eventually gives up.
        running = svc.recording_svc.current_session
        svc.record_started_at = None  # set immediately so status reflects stopped
        svc.auto_record_subject = None  # recording is ending; clear the auto label
        session = await asyncio.to_thread(
            _stop_recording_sync, running.session_id if running else None)
        if session:
            # Backend-owned auto-process: fires for ANY stop that reaches
            # this endpoint (Record view button, sidebar pill). The
            # frontend no longer triggers processing itself.
            _maybe_auto_process(session)
            return {"session_id": session.session_id, "audio_path": session.audio_path}
        # Another stop (the watchdog, or a second click) got there first
        # and is finishing this recording.
        raise HTTPException(status_code=409, detail="Not recording")
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Stop recording failed")
        raise HTTPException(status_code=500, detail=str(e))
