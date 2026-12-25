"""
Startup and shutdown hooks: background loops, crash recovery, pre-
warming, and the backend start and stop events.
"""

import asyncio
import time
from datetime import datetime

from routers import RouteTable, srv
from utils.access_log_redaction import install_access_log_redaction
from utils.session_activity import busy_session_ids

routes = RouteTable()


@routes.on_event("startup")
async def startup():
    # Here as well as in server.py's __main__, for a server started
    # another way.
    install_access_log_redaction()
    ACTIVE_CAPTURE_WINDOW_S = srv().ACTIVE_CAPTURE_WINDOW_S
    STATUS_SKIPPED_ACTIVE = srv().STATUS_SKIPPED_ACTIVE
    _AUTO_PROCESS_MAX_CRASH_RESUMES = srv()._AUTO_PROCESS_MAX_CRASH_RESUMES
    _AUTO_PROCESS_RESUME_MAX_AGE_H = srv()._AUTO_PROCESS_RESUME_MAX_AGE_H
    _GHOST_AUTO_PURGE_AGE_DAYS = srv()._GHOST_AUTO_PURGE_AGE_DAYS
    _auto_index_loop = srv()._auto_index_loop
    _auto_prep_brief_loop = srv()._auto_prep_brief_loop
    _auto_process_resume_decision = srv()._auto_process_resume_decision
    _auto_process_session = srv()._auto_process_session
    _auto_processed_sessions = srv()._auto_processed_sessions
    _copilot_runner = srv()._copilot_runner
    _emit_backend_start_event = srv()._emit_backend_start_event
    _ensure_auto_record_service = srv()._ensure_auto_record_service
    _export_sweep_loop = srv()._export_sweep_loop
    _parent_pid_watchdog = srv()._parent_pid_watchdog
    _reconcile_all_clients = srv()._reconcile_all_clients
    _reconcile_archive = srv()._reconcile_archive
    _retention_loop = srv()._retention_loop
    _scan_ghost_sessions = srv()._scan_ghost_sessions
    _stamp_auto_process_pending = srv()._stamp_auto_process_pending
    _stamp_processing_error = srv()._stamp_processing_error
    _watchdog_loop = srv()._watchdog_loop
    logger = srv().logger
    recover_orphans = srv().recover_orphans
    schedule_recheck = srv().schedule_recheck
    svc = srv().svc
    want_safe_mode = srv().want_safe_mode
    try:
        svc.load_settings()
        logger.info("Backend started")
    except Exception as e:
        logger.warning(f"Settings not yet configured: {e}")

    _emit_backend_start_event()

    # PARENT-PID WATCHDOG — first thing after settings. If our Tauri
    # shell dies, we exit within ~5 seconds.
    try:
        asyncio.create_task(_parent_pid_watchdog())
    except Exception as e:
        logger.error(f"Could not start parent-PID watchdog: {e}")

    # RECORDING WATCHDOG — runs on its own timer regardless of whether
    # the frontend is polling. Without this, an orphan backend (or one
    # whose UI has crashed) records forever because nothing evaluates
    # the auto-stop conditions.
    try:
        asyncio.create_task(_watchdog_loop())
    except Exception as e:
        logger.error(f"Could not start recording watchdog loop: {e}")

    # Co-Pilot ticks from here, whichever tab is open.
    try:
        asyncio.create_task(_copilot_runner.run_forever())
    except Exception as e:
        logger.error(f"Could not start the Co-Pilot loop: {e}")

    # Start the calendar-driven auto-recorder if the user left it on
    # last session. Safe no-op when settings load failed above.
    try:
        _ensure_auto_record_service()
    except Exception as e:
        logger.warning(f"AutoRecordService bootstrap failed: {e}")

    # Designated-Folder reconciliation sweep. Heals anything the
    # enqueue-on-mutation fast path missed: a folder set on another
    # device, an export that exhausted its retries while the mount was
    # offline, or meetings tagged by a build that predates this. Runs
    # off the startup path (to_thread) because it stats files on what
    # may be a cloud mount.
    async def _startup_reconcile() -> None:
        # Let the backend finish coming up first — reconciliation is
        # convergence, not urgency, and the export worker's own retry
        # schedule already covers the fast path.
        await asyncio.sleep(20)
        try:
            await asyncio.to_thread(_reconcile_all_clients)
        except Exception as e:
            logger.warning(f"Startup reconcile failed: {e}")
        try:
            await asyncio.to_thread(_reconcile_archive)
        except Exception as e:
            logger.warning(f"Startup archive reconcile failed: {e}")

    try:
        asyncio.create_task(_startup_reconcile())
    except Exception as e:
        logger.warning(f"Startup reconcile bootstrap failed: {e}")

    # Automatic old-audio cleanup. Previously the retention_enabled
    # setting was saved but never acted on; this task is what makes it
    # real. Independent of settings success above — it reads config
    # fresh each cycle and no-ops while disabled.
    try:
        asyncio.create_task(_retention_loop())
    except Exception as e:
        logger.warning(f"Auto-retention bootstrap failed: {e}")

    # Auto pre-meeting brief generator. Backend timer (not frontend-poll
    # driven) so briefs are ready even if the Record view isn't open.
    # No-ops while the setting is off.
    try:
        asyncio.create_task(_auto_prep_brief_loop())
        # Keeps Knowledge Folders indexed without anyone
        # remembering to click Reindex — see _auto_index_loop.
        asyncio.create_task(_auto_index_loop())
        # Makes "a missed trigger is a delay, never a permanent hole"
        # actually true, by running reconciliation on a schedule instead
        # of only at startup and on demand — see _sweep_recent_exports.
        asyncio.create_task(_export_sweep_loop())
    except Exception as e:
        logger.warning(f"Auto prep-brief bootstrap failed: {e}")

    # Crash recovery: if a previous run died mid-`/recording/stop`, merge
    # the orphan `_recording_*.wav` / `_loopback_*.wav` temp files into
    # real sessions so they appear in the Session Browser. Off-loop so a
    # slow merge on a big recording can't block the HTTP server coming up.
    def _recover_orphans(recheck_skipped: bool = True):
        try:
            if svc.settings is None or svc.session_svc is None:
                return
            results = recover_orphans(
                recordings_dir=svc.settings.recordings_dir,
                session_svc=svc.session_svc,
                # Read as the sweep goes, not once: it can run for
                # minutes, and a meeting may start and stop meanwhile.
                active_session_ids=busy_session_ids,
            )
            recovered = [r for r in results if r.get("status") == "recovered"]
            if recovered:
                logger.info(
                    f"Crash recovery: merged {len(recovered)} orphan "
                    f"recording(s) on startup"
                )
            # Temps still being written were skipped as live. That is
            # either a recording another process is running (it will
            # finalize them itself) or a crash leftover from a relaunch
            # within the activity window. One later pass, once that
            # window has passed, tells the two apart: a live recording
            # is still fresh and is skipped again, a leftover has gone
            # quiet and is recovered.
            skipped = [r for r in results
                       if r.get("status") == STATUS_SKIPPED_ACTIVE]
            if skipped and recheck_skipped:
                schedule_recheck(
                    ACTIVE_CAPTURE_WINDOW_S + 30,
                    lambda: _recover_orphans(recheck_skipped=False))
        except Exception as e:
            logger.exception(f"Crash recovery pass failed: {e}")

    def _audit_ghost_sessions():
        """Scan every session JSON in recordings_dir and flag the ones
        whose referenced audio_path doesn't exist on disk. Phantom
        sessions accumulated during v2.9.0's orphan-process incident —
        a session.json was written but the recording aborted before the
        WAV was finalized. The next process_full call fails with a
        cryptic 'no transcript' error.

        v2.12.0 extends this to AUTO-PURGE ghost stubs older than
        ``_GHOST_AUTO_PURGE_AGE_DAYS`` (14 days). Field repro 2026-06-26:
        69 ghosts accumulated on one machine — v2.11.1's JSON-first
        writes add one every time the backend crashes mid-recording or
        mid-finalize. Auto-purge keeps the list bounded; younger ghosts
        stay until the next user-driven cleanup (the new
        DELETE /ghost-sessions endpoint surfaces them in the UI)."""
        try:
            if svc.settings is None or svc.session_svc is None:
                return
            items = _scan_ghost_sessions(svc.settings.recordings_dir)
            if not items:
                return

            # Auto-purge the elderly. Each entry has age_days computed
            # against now by _scan_ghost_sessions.
            from pathlib import Path as _P
            old = [c for c in items if c["age_days"] >= _GHOST_AUTO_PURGE_AGE_DAYS]
            purged: list[str] = []
            for c in old:
                stem = f"session_{c['session_id']}"
                base = _P(c["json_path"]).parent
                try:
                    for sidecar in base.glob(f"{stem}.*"):
                        try:
                            sidecar.unlink()
                        except OSError:
                            pass
                    purged.append(c["session_id"])
                except Exception:  # nosec B110 - best-effort purge; one unreadable stub must not stop the rest
                    pass
            if purged:
                logger.info(
                    f"GHOST_SESSIONS: auto-purged {len(purged)} stub(s) "
                    f"older than {_GHOST_AUTO_PURGE_AGE_DAYS} days: "
                    f"{', '.join(purged[:10])}"
                    f"{' …' if len(purged) > 10 else ''}")

            still_present = [c for c in items if c["session_id"] not in set(purged)]
            if still_present:
                ids = [c["session_id"] for c in still_present]
                logger.warning(
                    f"GHOST_SESSIONS: {len(still_present)} session(s) have a "
                    f"session.json but no audio file on disk: "
                    f"{', '.join(ids[:10])}"
                    f"{' …' if len(still_present) > 10 else ''}. "
                    f"These will fail to process. Visit Settings → "
                    f"Cleanup or call DELETE /ghost-sessions to remove.")
        except Exception as e:
            logger.exception(f"Ghost session audit failed: {e}")

    # Pre-warm the slow stuff in background threads so the first frontend
    # request doesn't pay the latency. These populate module-level caches.
    import threading as _t

    # Resume auto-processing orphaned by a mid-processing backend death.
    # A segfault (the Windows 0xC0000005 class) kills the process with
    # no exception handler — the in-memory retry loop, dedup set, and
    # "Transcribing…" status all vanish, and before this pass nothing
    # ever picked the session back up: it sat unprocessed forever after
    # the UI said it was processing. Runs AFTER crash recovery (which
    # may finalize the very session that needs processing). Poison-pill
    # capped: a session that repeatedly crashes the backend gets a
    # visible processing_error instead of an infinite boot-crash loop.
    _loop = asyncio.get_running_loop()

    def _resume_orphaned_auto_process():
        try:
            if svc.settings is None or svc.session_svc is None:
                return
            rows = svc.session_svc.list_sessions()
            for row in rows:
                if row.get("has_transcript"):
                    continue  # processing completed; stale marker is moot
                sid = row.get("session_id") or ""
                if not sid or sid in _auto_processed_sessions:
                    continue
                session = svc.session_svc.load_full(sid)
                marker = getattr(session, "auto_process_pending", None) \
                    if session else None
                if not isinstance(marker, dict):
                    continue
                verdict = _auto_process_resume_decision(marker, datetime.now())
                if verdict == "give_up":
                    logger.error(
                        f"[auto-process] session {sid} crashed the backend "
                        f"{marker.get('resumes')}+ times mid-processing — "
                        f"giving up (run Process manually)")
                    _stamp_processing_error(
                        sid,
                        "Processing crashed repeatedly (likely during "
                        "transcription). Try Process manually; if it keeps "
                        "failing, the audio file may trigger a native bug.")
                    _stamp_auto_process_pending(sid, None)
                    continue
                if verdict == "stale":
                    logger.warning(
                        f"[auto-process] session {sid} has a stale pending "
                        f"marker (> {_AUTO_PROCESS_RESUME_MAX_AGE_H}h) — "
                        f"not auto-resuming")
                    _stamp_processing_error(
                        sid, "Auto-processing was interrupted and is too old "
                             "to auto-resume — run Process manually.")
                    _stamp_auto_process_pending(sid, None)
                    continue
                # resume
                resumes = int(marker.get("resumes", 0)) + 1
                _auto_processed_sessions.add(sid)
                _stamp_auto_process_pending(sid, {**marker, "resumes": resumes})
                logger.info(
                    f"[auto-process] resuming session {sid} after backend "
                    f"restart (crash-resume {resumes}/"
                    f"{_AUTO_PROCESS_MAX_CRASH_RESUMES})")
                asyncio.run_coroutine_threadsafe(
                    _auto_process_session(
                        sid,
                        str(marker.get("template") or "General"),
                        bool(marker.get("follow_up", False)),
                    ),
                    _loop,
                )
        except Exception as e:
            logger.exception(f"[auto-process] resume pass failed: {e}")

    def _recover_then_resume():
        _recover_orphans()
        _resume_orphaned_auto_process()
        # Last: it reports, and after two weeks deletes, sessions with no
        # audio file. Run beside the recovery it could name, or purge, a
        # session whose audio was about to be recovered.
        _audit_ghost_sessions()

    _t.Thread(target=_recover_then_resume, daemon=True).start()

    def _prewarm_audio():
        # Skipped in safe mode: this is the other half of the PortAudio
        # collision that crash-looped the backend, and it is pure
        # optimisation — the device lists are rebuilt on demand, just
        # more slowly the first time.
        if want_safe_mode():
            logger.warning("SAFE MODE: skipping audio device pre-warm.")
            return
        try:
            from core.audio_capture import list_input_devices, list_output_devices
            t0 = time.time()
            list_input_devices()
            list_output_devices()
            logger.info(f"Audio device cache warmed in {time.time()-t0:.1f}s")
        except Exception as e:
            logger.warning(f"Audio device pre-warm failed: {e}")

    # NOTE: We intentionally do NOT pre-warm the calendar here.
    # Outlook COM occasionally hangs for 30-60s on the first call (usually
    # waiting on Exchange). If that hang happens in the pre-warm thread it
    # holds the Outlook lock, making the first user-triggered Refresh also
    # appear to hang. Better UX is: first calendar fetch runs on-demand
    # when the user first opens the Record view or the CalendarMonitor
    # fires. If that fetch hangs, the frontend's own timeout handling +
    # the in-flight dedup short wait keep the UI responsive.

    _t.Thread(target=_prewarm_audio, daemon=True).start()

    def _backfill_search_index():
        """Walk every processed session that doesn't have an embedding
        sidecar yet and index it. Runs once at startup, in the
        background, so the user never has to click 'Index N sessions'
        manually — it just happens.

        Cheap: each session takes ~0.1-1s on CPU MiniLM. A user with
        100 unindexed sessions sees the count tick down over ~1 minute
        in Settings → Semantic Index without lifting a finger.

        We avoid logging the per-session loop at INFO level — only the
        start/end of the run, and only when there's actual work to do.
        Otherwise this would spam backend.log on every launch even when
        the index is already complete.
        """
        try:
            if svc.search_svc is None:
                return
            # Quick gate before doing anything: only do this work if the
            # AI provider is actually configured. Otherwise the embedding
            # backend hasn't been used and there's nothing meaningful
            # to index against.
            recordings_dir = svc.search_svc._session_service.recordings_dir
            all_sessions = svc.search_svc._session_service.list_sessions()
            missing = [
                s for s in all_sessions
                if s.get("has_transcript")
                # A session with only a legacy .embeddings.pkl
                # (pre-migration, never loaded — see
                # services/search_service.py) has no .npz here and is
                # correctly treated as still needing a rebuild.
                and not (recordings_dir / f"session_{s['session_id']}.embeddings.npz").exists()
            ]
            if not missing:
                return
            logger.info(
                f"Background search-index backfill: {len(missing)} "
                f"processed session(s) need embeddings.")
            indexed = 0
            for s in missing:
                try:
                    if svc.search_svc.index_session(s["session_id"]):
                        indexed += 1
                except Exception as e:
                    logger.warning(
                        f"Backfill failed for {s['session_id']}: {e}")
            logger.info(
                f"Background search-index backfill: indexed {indexed} "
                f"of {len(missing)} session(s).")
        except Exception as e:
            # Never let this background pass take the backend down —
            # search index isn't critical for app usability.
            logger.exception(f"Background backfill aborted: {e}")

    _t.Thread(target=_backfill_search_index, daemon=True).start()


@routes.on_event("shutdown")
async def _shutdown_event_log():
    """``backend.stop`` — the counterpart that makes ``backend.start``
    readable.

    A start with no preceding stop is an unclean exit: a native crash,
    a force-quit, or the parent-PID watchdog firing. That distinction
    currently requires eyeballing timestamps in backend.log against
    rust.log, and it is the first question asked whenever a recording
    goes missing. This handler does not run on a 0xC0000005 — that is
    exactly what makes its absence informative."""
    _emit_backend_stop = srv()._emit_backend_stop
    srv().cancel_recheck()
    _emit_backend_stop("shutdown_event")
