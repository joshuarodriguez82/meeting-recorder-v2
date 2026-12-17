"""
Co-Pilot modes, meeting types, and active selection (/copilot/*,
/settings/copilot-active).
"""

import asyncio
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel
from config.settings import Settings

from routers import RouteTable, srv

routes = RouteTable()


class CoPilotPromptUpsertRequest(BaseModel):
    prompt: str


@routes.get("/copilot/modes")
async def get_copilot_modes():
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_mode_svc:
        return []
    return await asyncio.to_thread(
        lambda: [_mode_dict(m) for m in svc.copilot_mode_svc.list_all()])


@routes.put("/copilot/modes/{name}")
async def put_copilot_mode(name: str, req: CoPilotPromptUpsertRequest):
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_mode_svc:
        raise HTTPException(status_code=503, detail="Mode service not initialized")
    try:
        m = await asyncio.to_thread(svc.copilot_mode_svc.upsert, name, req.prompt)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _mode_dict(m)


@routes.delete("/copilot/modes/{name}")
async def delete_copilot_mode(name: str):
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_mode_svc:
        raise HTTPException(status_code=503, detail="Mode service not initialized")
    await asyncio.to_thread(svc.copilot_mode_svc.delete, name)
    return {"ok": True}


@routes.post("/copilot/modes/{name}/reset")
async def reset_copilot_mode(name: str):
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_mode_svc:
        raise HTTPException(status_code=503, detail="Mode service not initialized")
    m = await asyncio.to_thread(svc.copilot_mode_svc.reset, name)
    if not m:
        raise HTTPException(
            status_code=400,
            detail=f"'{name}' isn't a default mode — nothing to reset to.")
    return _mode_dict(m)


@routes.get("/copilot/meeting-types")
async def get_copilot_meeting_types():
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_meeting_type_svc:
        return []
    return await asyncio.to_thread(
        lambda: [_mode_dict(m) for m in svc.copilot_meeting_type_svc.list_all()])


@routes.put("/copilot/meeting-types/{name}")
async def put_copilot_meeting_type(name: str, req: CoPilotPromptUpsertRequest):
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_meeting_type_svc:
        raise HTTPException(status_code=503, detail="Meeting-type service not initialized")
    try:
        m = await asyncio.to_thread(
            svc.copilot_meeting_type_svc.upsert, name, req.prompt)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _mode_dict(m)


@routes.delete("/copilot/meeting-types/{name}")
async def delete_copilot_meeting_type(name: str):
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_meeting_type_svc:
        raise HTTPException(status_code=503, detail="Meeting-type service not initialized")
    await asyncio.to_thread(svc.copilot_meeting_type_svc.delete, name)
    return {"ok": True}


@routes.post("/copilot/meeting-types/{name}/reset")
async def reset_copilot_meeting_type(name: str):
    _mode_dict = srv()._mode_dict
    svc = srv().svc
    svc.load_settings()
    if not svc.copilot_meeting_type_svc:
        raise HTTPException(status_code=503, detail="Meeting-type service not initialized")
    m = await asyncio.to_thread(svc.copilot_meeting_type_svc.reset, name)
    if not m:
        raise HTTPException(
            status_code=400,
            detail=f"'{name}' isn't a default meeting type — nothing to reset to.")
    return _mode_dict(m)


class CoPilotActiveModeRequest(BaseModel):
    mode: Optional[str] = None
    meeting_type: Optional[str] = None


@routes.post("/settings/copilot-active")
async def set_copilot_active(req: CoPilotActiveModeRequest):
    """Update the active co-pilot mode + meeting type. Either field
    optional — pass only the one you're changing. Persists to
    config.env so the choice survives restarts."""
    svc = srv().svc
    # Local import — `dataclasses` isn't imported at module level.
    # The sibling `/settings/live-copilot` endpoint imports it the
    # same way (line 2155). v2.9.0 shipped without this import here,
    # producing a NameError on every mid-recording mode/type change.
    import dataclasses
    s = svc.load_settings()
    new_mode = (req.mode or s.live_copilot_mode or "SA").strip()
    new_type = (req.meeting_type or s.live_copilot_meeting_type or "General").strip()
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
        live_copilot_enabled=s.live_copilot_enabled,
        live_ai_provider=s.live_ai_provider,
        live_claude_model=s.live_claude_model,
        live_openai_api_key=s.live_openai_api_key,
        live_openai_base_url=s.live_openai_base_url,
        live_anthropic_api_key=s.live_anthropic_api_key,
        live_copilot_mode=new_mode,
        live_copilot_meeting_type=new_type,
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
    svc.settings = dataclasses.replace(
        s, live_copilot_mode=new_mode, live_copilot_meeting_type=new_type)
    return {"mode": new_mode, "meeting_type": new_type}
