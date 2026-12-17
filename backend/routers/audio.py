"""Audio device enumeration, mic probe, and sync-risk routes (/audio/*)."""

import asyncio

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/audio/devices")
async def get_audio_devices(refresh: bool = False):
    list_input_devices = srv().list_input_devices
    list_output_devices = srv().list_output_devices
    refresh_devices = srv().refresh_devices
    # sd.query_devices() is synchronous and can take 1-3s on Windows
    # (Bluetooth stack enumeration). Run in a thread so the event loop
    # stays responsive for other endpoints.
    #
    # refresh=true re-scans the hardware first, so a headset connected
    # since launch appears without restarting the app (see
    # core.audio_capture.refresh_devices). `refreshed` says whether that
    # happened — it is skipped while a capture stream is open.
    def _list_both():
        refreshed = refresh_devices() if refresh else False
        return {"input": list_input_devices(),
                "output": list_output_devices(),
                "refreshed": refreshed}
    return await asyncio.to_thread(_list_both)


@routes.post("/audio/probe-mic")
async def probe_mic(index: int):
    """Open the selected microphone, release it, and report what happened.

    Backs the Record tab's readiness indicator, which used to be green
    whenever a device was merely SELECTED — it had never been opened, so
    the app asserted a readiness it had not tested and the first anyone
    heard otherwise was Start Recording failing (field report
    2026-09-09).

    REFUSED WHILE RECORDING. Every PortAudio entry point in this process
    is serialised because two threads inside the library at once is the
    2026-08-20 access violation that boot-looped the backend sixteen
    times. Knowing whether a mic is free is not worth any part of that,
    and during a recording the answer is already known.
    """
    logger = srv().logger
    probe_mic_device = srv().probe_mic_device
    svc = srv().svc
    if svc.recording_svc is not None and svc.recording_svc.is_recording:
        return {
            "ok": True,
            "message": "Recording in progress — the microphone is open and "
                       "working.",
            "detail": None,
            "device": None, "channels": None, "samplerate": None,
        }
    try:
        return await asyncio.to_thread(probe_mic_device, index)
    except Exception as e:  # noqa: BLE001
        # A probe that itself falls over must not read as a working mic.
        logger.exception("Mic probe raised")
        return {
            "ok": False,
            "message": "The microphone could not be checked.",
            "detail": str(e),
            "device": None, "channels": None, "samplerate": None,
        }


@routes.get("/audio/sync-risk")
async def get_audio_sync_risk(mic: str = "", loopback: str = ""):
    """
    Compare the Windows shared-mode mix format of the mic vs. the
    selected System Audio loopback device. The Record-view banner uses
    this to warn the user about default-format mismatches that cause
    mic↔loopback drift on long recordings (v2.10.5 field repro: 16-bit
    mic + 24-bit speakers = ~31 s drift over a 49-min meeting).

    Returns a dict with `ok / level / reason / mic_format /
    loopback_format / fix_hint`. The frontend renders a banner whenever
    level != "ok". On non-Windows (or when pycaw is unavailable) we
    return level="unknown" and the UI hides the banner — the warning
    can't be authoritative on macOS / Linux where the OS audio stack
    handles format conversion differently.

    Both query params are optional. When empty (e.g. the user hasn't
    selected a device yet) we short-circuit to "unknown" so the
    endpoint stays cheap to poll.
    """
    svc = srv().svc
    if not mic or not loopback:
        return {
            "ok": True, "level": "unknown",
            "reason": None,
            "mic_format": None, "loopback_format": None, "fix_hint": None,
        }

    # Kill switch: Settings.audio_mix_format_lookup_enabled (default
    # True). False skips the lookup entirely — no subprocess spawn, no
    # pycaw involvement anywhere. See core/audio_format_inspector.py's
    # module docstring for why this is the only degraded mode offered.
    lookup_enabled = bool(
        getattr(svc.settings, "audio_mix_format_lookup_enabled", True))

    def _do():
        from core.audio_format_inspector import (
            compare_formats, get_device_mix_format,
        )
        mic_fmt = get_device_mix_format(mic, "input", enabled=lookup_enabled)
        loop_fmt = get_device_mix_format(
            loopback, "output", enabled=lookup_enabled)
        return compare_formats(mic_fmt, loop_fmt)
    return await asyncio.to_thread(_do)
