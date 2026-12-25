"""
Settings routes: read the app settings and save changes to them (GET and
POST /settings).
"""

import asyncio
from pathlib import Path
from fastapi import HTTPException
from pydantic import BaseModel

from config.settings import not_one_line, without_quotes
from routers import RouteTable, srv
from services import hub_push_service, portal_push_service
from services.portal_push_service import base_url_error as portal_url_error
from utils.endpoint_guard import llm_base_url_error
from utils.finalize_gate import finalize_running

routes = RouteTable()


class SettingsDTO(BaseModel):
    anthropic_api_key: str
    hf_token: str
    whisper_model: str
    # ISO code or "auto". Optional so an older frontend that
    # does not send it keeps working and lands on "en".
    whisper_language: str = "en"
    max_speakers: int
    recordings_dir: str
    email_to: str
    claude_model: str
    notify_minutes_before: int
    auto_process_after_stop: bool
    launch_on_startup: bool
    auto_follow_up_email: bool
    retention_enabled: bool
    auto_index_knowledge: bool = True
    auto_index_interval_minutes: int = 15
    retention_processed_days: int
    retention_unprocessed_days: int
    is_configured: bool
    # AI provider selection. Defaults preserve existing behavior for
    # clients that predate this field — they'll just round-trip empty
    # strings and stay on Anthropic.
    ai_provider: str = "anthropic"
    openai_api_key: str = ""
    openai_base_url: str = ""
    # Streaming live-transcription preview during recording. Default
    # True; set False on slower machines or for calls where the user
    # finds the live preview noisy / inaccurate (the canonical
    # post-stop transcript runs regardless).
    live_transcription_enabled: bool = True
    # Auto-screenshot cadence during recording. 0 = off (manual button
    # only). The frontend's record-view fires the screenshot capture
    # on a setInterval while a session is active.
    auto_screenshot_interval_minutes: int = 0
    # Auto-stop watchdog. Defaults match Settings.from_env: warnings on,
    # auto-stops opt-in, 4h hard cap. 0 disables a given trigger.
    silence_warn_min: int = 5
    silence_stop_min: int = 0
    overrun_warn_min: int = 5
    overrun_stop_min: int = 0
    hard_cap_hours: int = 4
    # Calendar-driven auto-start. Defaults off — user opts in via the
    # toggle on the Record view. Persisted across restarts.
    auto_record_enabled: bool = False
    # Live in-call co-pilot panel. Defaults off — it makes one LLM call
    # every ~45s of recording, so users opt in.
    live_copilot_enabled: bool = False
    # Optional separate LLM for the live co-pilot. Empty strings (the
    # default) mean "reuse the main provider config". Set
    # live_ai_provider to "openai" + a base_url to point ticks at a
    # local Ollama / a free OpenRouter model.
    live_ai_provider: str = ""
    live_claude_model: str = ""
    live_openai_api_key: str = ""
    live_openai_base_url: str = ""
    portal_url: str = ""
    live_anthropic_api_key: str = ""
    # Active co-pilot persona + meeting-type modifier. Names resolve
    # through CoPilotModeService / CoPilotMeetingTypeService; the
    # prompts themselves are edited in Settings as their own library.
    # Defaults match what those services seed: SA persona, General type.
    live_copilot_mode: str = "SA"
    live_copilot_meeting_type: str = "General"
    # Polling intervals (seconds). Wide = full ~10 min window, hot =
    # last ~90s. Hot=0 disables the hot tier (only wide runs).
    live_copilot_wide_interval_sec: int = 45
    live_copilot_hot_interval_sec: int = 0
    # Free-text context the SA pins for the live co-pilot — appended to
    # every coach_tick prompt as authoritative role / topic framing.
    # Examples: "Current engagement is a Genesys → Connect migration for
    # a healthcare client, ~800 agents, focus on PHI compliance." Empty
    # by default so the baked-in SA-flavored prompt runs as-is.
    copilot_custom_context: str = ""
    # Opt-in toggle for the "Today" daily-briefing tab. OFF by default —
    # depends on the user running an M365 Copilot scheduled prompt and
    # pasting its output in. Persisted; gates the nav item + default
    # landing view on the frontend.
    today_view_enabled: bool = False
    # Auto pre-meeting brief: generate a brief shortly before each calendar
    # meeting and notify when ready. OFF by default (one LLM call/meeting).
    auto_prep_brief_enabled: bool = False
    auto_prep_brief_lead_min: int = 10
    # Root network folder for background per-client exports ("Cloud
    # Mirror"). Empty = off. See services/export_worker.py.
    cloud_mirror_dir: str = ""
    # Session Archive: roaming folder for session JSONs so a library
    # shows up on every machine pointed at the same synced folder.
    # Field report 2026-08-07 — see config/settings.py's
    # session_archive_dir docstring and _session_archive_dir() below.
    session_archive_dir: str = ""
    # Speech-boundary chunking for the live transcript (default on) —
    # see config/settings.py's field docstring and
    # core/live_transcriber.py (field report 2026-08-10, Zoom notetaker
    # parity). False falls back to the legacy fixed-15s-window path.
    live_vad_enabled: bool = True
    # Live "Speaker 1 / Speaker 2" labelling of the far-end stream in
    # the live transcript preview. Default on. False keeps every
    # loopback segment on the plain "them" label and skips all live
    # embedding work — the escape hatch for the over-splitting /
    # wrong-name behavior in field report 2026-08-11. See
    # config/settings.py's live_speaker_split_enabled docstring and
    # core/live_speakers.py's threshold notes.
    live_speaker_split_enabled: bool = True
    # Device the pyannote speaker-diarization pipeline loads on. "auto"
    # (default) preserves pre-2026-08-11 behavior (CUDA > MPS > CPU).
    # "cpu" forces CPU — the workaround for the field-reported
    # 0xC0000005 crash a few seconds after recording stop, believed
    # caused by faster-whisper's CUDA/cuDNN runtime and pyannote's
    # separate CUDA/cuDNN runtime colliding in one process. "cuda" forces
    # GPU, falling back to CPU with a warning if none is present. See
    # config/settings.py's diarization_device docstring and
    # core/diarization.py's _resolve_device.
    diarization_device: str = "auto"
    # Kill switch for the pycaw-backed WASAPI mix-format lookup behind
    # /audio/sync-risk. Default True — the lookup runs subprocess-
    # isolated (never in-process) as of v2.25.1. False skips it
    # entirely (sync-risk reports "unknown"). See
    # config/settings.py's audio_mix_format_lookup_enabled docstring
    # and core/audio_format_inspector.py.
    audio_mix_format_lookup_enabled: bool = True
    # Offline acoustic echo cancellation for the mic channel during
    # finalize (before the mic+loopback mix). Helps when recording
    # with an external mic + speakers (not a headset): unmuting lets
    # the far-end caller's voice come back out of the speakers and get
    # picked up a second time on the mic, duplicating that speech in
    # the transcript under the user's own name and degrading speaker
    # diarization. Default False — off while this is validated; a
    # rejected/failed attempt always falls back to the untouched mic,
    # never damages the recording. See config/settings.py's
    # echo_cancellation_enabled docstring and utils/aec.py.
    echo_cancellation_enabled: bool = False
    # Kill switch for the SQLite session-list index. Default True — see
    # config/settings.py's session_index_enabled docstring and
    # services/session_index.py. False forces every /sessions read back
    # onto the old direct-scan path (services/session_service.py's
    # _list_sessions_direct).
    session_index_enabled: bool = True
    # Kill switch for channel-aware diarization. Default True — see
    # config/settings.py's channel_attribution_enabled docstring and
    # core/channel_attribution.py. False makes speaker attribution
    # depend purely on voice similarity again (no channel override, no
    # sidecar written at finalize).
    channel_attribution_enabled: bool = True
    # Which calendar source(s) the backend may consult. "auto" (default)
    # preserves existing behavior: local calendar (Outlook COM / macOS
    # EventKit) + Chrome-extension events, merged. "outlook" is local
    # calendar only. "extension" NEVER touches Outlook COM / EventKit —
    # for a user whose tenant throws a Microsoft sign-in prompt every
    # time the app touches Outlook (field report 2026-08-14). "off"
    # disables calendar data entirely. See config/settings.py's
    # calendar_source docstring and services/calendar_service.py, the
    # single choke point that enforces this for every caller.
    calendar_source: str = "auto"


@routes.get("/settings", response_model=SettingsDTO)
async def get_settings():
    svc = srv().svc
    s = svc.load_settings()
    return SettingsDTO(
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
        is_configured=s.is_configured,
        ai_provider=s.ai_provider or "anthropic",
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
        live_copilot_enabled=s.live_copilot_enabled,
        live_ai_provider=s.live_ai_provider,
        live_claude_model=s.live_claude_model,
        live_openai_api_key=s.live_openai_api_key,
        live_openai_base_url=s.live_openai_base_url,
        portal_url=getattr(s, "portal_url", ""),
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


@routes.post("/settings")
async def save_settings(payload: SettingsDTO):
    Settings = srv().Settings
    _ensure_auto_record_service = srv()._ensure_auto_record_service
    _reconcile_archive = srv()._reconcile_archive
    logger = srv().logger
    svc = srv().svc
    # Refuse if a recording is in progress: it reads the settings again
    # when it is stopped, and with another recordings folder by then its
    # audio and its session would end up in different places.
    if svc.recording_svc is not None and svc.recording_svc.is_recording:
        raise HTTPException(
            status_code=409,
            detail=(
                "A recording is currently in progress. Stop it before "
                "saving Settings — otherwise the in-flight capture loses "
                "track of where it's writing and the audio can't be "
                "finalized cleanly."
            ),
        )

    payload = payload.model_copy(
        update=without_quotes(payload.model_dump()))
    broken = not_one_line(payload.model_dump())
    if broken:
        raise HTTPException(
            status_code=400,
            detail=("These settings must be a single line of text: "
                    + ", ".join(n.replace("_", " ") for n in broken) + "."),
        )

    # A base URL decides where transcript text and the stored key for
    # that endpoint are sent. Checked before anything is written, so a
    # refused value leaves the saved settings as they were. The rules
    # are in utils/endpoint_guard.py.
    for label, value in (
        ("AI provider", payload.openai_base_url),
        ("Live Co-Pilot", payload.live_openai_base_url),
    ):
        reason = llm_base_url_error((value or "").strip())
        if reason:
            raise HTTPException(
                status_code=400,
                detail=f"{label} Base URL {reason}.",
            )

    # The portal address gets the same treatment, once it changes: a
    # push checks it again, and one saved by an older version should not
    # keep the other settings from being saved.
    new_portal = (payload.portal_url or "").strip().rstrip("/")
    old_portal = getattr(svc.settings, "portal_url", "") or ""
    if new_portal and new_portal != old_portal:
        reason = portal_url_error(new_portal)
        if reason:
            raise HTTPException(
                status_code=400, detail=f"SA Tools Portal: {reason}.")

    # Capture the previous launch_on_startup value BEFORE writing the new
    # one — we only call into the OS to install/remove the auto-launch
    # entry when it actually changes. Otherwise every Save Settings click
    # would hammer the LaunchAgent / Startup folder.
    prev_launch = bool(svc.settings.launch_on_startup) if svc.settings else False

    # Capture previous recordings_dir so we can migrate client/template
    # state if the user is changing folders. load_settings()'s own
    # migration path only knows about the legacy USER_DATA_DIR location;
    # it can't see the *previously-active* recordings_dir, which is what
    # holds the live state when a user changes folders mid-session.
    prev_recordings_dir = (
        svc.settings.recordings_dir if svc.settings else None
    )

    # Capture the previous Session Archive folder so we know AFTER the
    # save whether it actually changed — that's what decides whether we
    # kick a background reconcile (see below).
    prev_archive_dir = (
        (svc.settings.session_archive_dir or "").strip() if svc.settings else ""
    )

    # The same goes for a meeting that is being finished or processed.
    if (payload.recordings_dir != prev_recordings_dir
            and (svc.is_processing or finalize_running())):
        raise HTTPException(
            status_code=409,
            detail=("A meeting is still being processed. Change the "
                    "recordings folder once it is done. Nothing was saved."),
        )

    # The app cannot start without its recordings folder, so a new one is
    # made before it is saved: saved first, a folder that cannot be made
    # left the app failing at every start, with no Settings to fix it in.
    if payload.recordings_dir != prev_recordings_dir:
        try:
            Path(payload.recordings_dir or ".").mkdir(
                parents=True, exist_ok=True)
        except (OSError, ValueError) as e:
            raise HTTPException(
                status_code=400,
                detail=("The recordings folder cannot be used: "
                        f"{payload.recordings_dir} ({e}). "
                        "Nothing was saved."),
            ) from e

    # Validate the Session Archive folder BEFORE writing it. Deliberately
    # does NOT mkdir a missing path — this setting exists specifically to
    # point at a cloud-synced folder shared with another machine, and a
    # typo'd path (or a Drive/OneDrive mount that hasn't come up yet)
    # must surface as an error immediately rather than silently creating
    # a fresh, empty, un-synced folder that looks like it's "working"
    # (field report 2026-08-07).
    new_archive_dir = (payload.session_archive_dir or "").strip()
    if new_archive_dir and not Path(new_archive_dir).expanduser().is_dir():
        raise HTTPException(
            status_code=400,
            detail=(
                f"Session Archive folder does not exist: {new_archive_dir}. "
                "Create the folder first (or fix the path) — an "
                "unreachable sync path should surface here, not be "
                "created and silently start out empty."
            ),
        )

    Settings.save_to_env(
        anthropic_api_key=payload.anthropic_api_key,
        hf_token=payload.hf_token,
        whisper_model=payload.whisper_model,
        whisper_language=payload.whisper_language,
        max_speakers=payload.max_speakers,
        recordings_dir=payload.recordings_dir,
        email_to=payload.email_to,
        claude_model=payload.claude_model,
        notify_minutes_before=payload.notify_minutes_before,
        auto_process_after_stop=payload.auto_process_after_stop,
        launch_on_startup=payload.launch_on_startup,
        auto_follow_up_email=payload.auto_follow_up_email,
        retention_enabled=payload.retention_enabled,
        auto_index_knowledge=payload.auto_index_knowledge,
        auto_index_interval_minutes=payload.auto_index_interval_minutes,
        retention_processed_days=payload.retention_processed_days,
        retention_unprocessed_days=payload.retention_unprocessed_days,
        ai_provider=payload.ai_provider or "anthropic",
        openai_api_key=payload.openai_api_key,
        openai_base_url=(payload.openai_base_url or "").strip(),
        live_transcription_enabled=payload.live_transcription_enabled,
        auto_screenshot_interval_minutes=payload.auto_screenshot_interval_minutes,
        silence_warn_min=max(0, payload.silence_warn_min),
        silence_stop_min=max(0, payload.silence_stop_min),
        overrun_warn_min=max(0, payload.overrun_warn_min),
        overrun_stop_min=max(0, payload.overrun_stop_min),
        hard_cap_hours=max(0, payload.hard_cap_hours),
        auto_record_enabled=bool(payload.auto_record_enabled),
        live_copilot_enabled=bool(payload.live_copilot_enabled),
        live_ai_provider=(payload.live_ai_provider or "").strip(),
        live_claude_model=(payload.live_claude_model or "").strip(),
        live_openai_api_key=payload.live_openai_api_key or "",
        live_openai_base_url=(payload.live_openai_base_url or "").strip(),
        portal_url=new_portal,
        live_anthropic_api_key=payload.live_anthropic_api_key or "",
        live_copilot_mode=(payload.live_copilot_mode or "").strip() or "SA",
        live_copilot_meeting_type=(payload.live_copilot_meeting_type or "").strip() or "General",
        live_copilot_wide_interval_sec=max(15, min(300, payload.live_copilot_wide_interval_sec or 45)),
        live_copilot_hot_interval_sec=max(0, min(60, payload.live_copilot_hot_interval_sec or 0)),
        copilot_custom_context=(payload.copilot_custom_context or "").strip(),
        today_view_enabled=bool(payload.today_view_enabled),
        auto_prep_brief_enabled=bool(payload.auto_prep_brief_enabled),
        auto_prep_brief_lead_min=max(1, min(120, payload.auto_prep_brief_lead_min or 10)),
        cloud_mirror_dir=(payload.cloud_mirror_dir or "").strip(),
        session_archive_dir=new_archive_dir,
        live_vad_enabled=bool(payload.live_vad_enabled),
        live_speaker_split_enabled=bool(payload.live_speaker_split_enabled),
        diarization_device=(payload.diarization_device or "auto").strip().lower(),
        audio_mix_format_lookup_enabled=bool(payload.audio_mix_format_lookup_enabled),
        echo_cancellation_enabled=bool(payload.echo_cancellation_enabled),
        session_index_enabled=bool(payload.session_index_enabled),
        channel_attribution_enabled=bool(
            payload.channel_attribution_enabled),
        calendar_source=(payload.calendar_source or "auto").strip().lower(),
    )
    # If the recordings folder changed, migrate client + template state
    # from the previous folder to the new one. Copy, not move, so the
    # old location keeps working if the user reverts. load_settings()'s
    # own migration covers the USER_DATA_DIR→recordings_dir first-launch
    # path; this handles the recordings_dir→other-recordings_dir change.
    new_recordings_dir = (payload.recordings_dir or "").strip()
    if (prev_recordings_dir
            and new_recordings_dir
            and prev_recordings_dir != new_recordings_dir):
        import shutil as _shutil
        from pathlib import Path as _Path
        for _filename in (
            "client_configs.json", "summary_templates.json",
            "owner_aliases.json", hub_push_service.BINDINGS_FILENAME,
            portal_push_service.BINDINGS_FILENAME,
        ):
            _old = _Path(prev_recordings_dir) / _filename
            _new = _Path(new_recordings_dir) / _filename
            if _old.exists() and not _new.exists():
                try:
                    _new.parent.mkdir(parents=True, exist_ok=True)
                    _shutil.copy2(_old, _new)
                    logger.info(
                        f"Migrated {_filename} on folder change: "
                        f"{_old} -> {_new}")
                except Exception as _e:
                    logger.warning(
                        f"Migration of {_filename} on folder change "
                        f"failed: {_e}")

    # Force reload
    svc.reload_settings()

    # Toggle the auto-record loop to match the freshly-saved flag.
    try:
        _ensure_auto_record_service()
    except Exception as e:
        logger.warning(f"AutoRecordService toggle failed: {e}")

    # Apply launch-on-login state to the OS only on actual transitions.
    # The startup_shortcut module is platform-aware: Windows installs a
    # .lnk in the Startup folder, macOS installs a LaunchAgent plist,
    # Linux is a no-op. Failures are logged but don't block the save —
    # the user can re-toggle later if they fix the underlying issue
    # (e.g. denied LaunchAgents permission on locked-down Macs).
    if bool(payload.launch_on_startup) != prev_launch:
        try:
            from utils.startup_shortcut import apply as apply_startup
            await asyncio.to_thread(apply_startup, bool(payload.launch_on_startup))
        except Exception as e:
            logger.warning(f"launch_on_startup transition failed: {e}")

    # If the Session Archive folder actually changed (set, cleared, or
    # repointed), kick a reconcile in the background right away rather
    # than waiting for the next process/export to trigger one — that's
    # what makes existing sessions start populating the shared folder
    # immediately instead of only "the next meeting onward" (field
    # report 2026-08-07). Fire-and-forget: _reconcile_archive() only
    # enqueues onto the ExportWorker, it doesn't copy inline, so this
    # returns fast either way — the background task is purely so a slow
    # rglob over a huge library can't delay the Settings save response.
    if new_archive_dir != prev_archive_dir:
        async def _archive_reconcile_after_save() -> None:
            try:
                queued = await asyncio.to_thread(_reconcile_archive)
                if queued:
                    logger.info(
                        f"Archive reconcile after settings save queued "
                        f"{queued} session(s)")
            except Exception as e:
                logger.warning(
                    f"Archive reconcile after settings save failed: {e}")
        asyncio.create_task(_archive_reconcile_after_save())

    return {"ok": True}
