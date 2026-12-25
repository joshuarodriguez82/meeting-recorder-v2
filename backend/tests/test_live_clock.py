"""
The live transcript's two clocks, and a worker that cannot fall over.

Live text carries a time, and three things compare the mic's times with
the far end's: the window of recent lines the co-pilot reads, the check
for a mic that hears the call through speakers, and the removal of lines
both streams heard. Each stream's clock is its count of samples received,
and Windows system audio delivers no samples while nothing plays. The
recording fills those gaps with silence (core/loopback_gaps.py); the live
side was never told of them. So the far end's clock fell behind by every
quiet stretch so far, and once that came to 90 seconds the co-pilot
stopped seeing the far end at all.

The other half: transcription is lazy, the exception for "out of memory"
comes while its results are being read, and that was outside every
handler. One bad chunk ended the live transcript for the rest of the
meeting, while audio kept piling up behind it.
"""

import threading
import time as real_time
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from tests._app_import import _stub_optional_modules

_stub_optional_modules()

from core import audio_capture as ac  # noqa: E402
from core import live_transcriber as lt_mod  # noqa: E402
from core.live_mic_bleed import MicBleedGate  # noqa: E402
from core.live_transcriber import (  # noqa: E402
    KEEP_BACKLOG_S, MAX_BACKLOG_S, VAD_HARD_CEILING_S, LiveTranscriber,
    _SourceBuffer,
)
from services import recording_service as rs  # noqa: E402

SR = 16000


def _speech(seconds, amp=0.3):
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _quiet(seconds):
    return np.zeros(int(seconds * SR), dtype=np.float32)


class _Clock:
    """Stands in for the time module inside core.live_transcriber."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, s):
        real_time.sleep(0.001)


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(lt_mod, "time", c)
    return c


class _Model:
    """Hears one line per chunk, spanning it."""

    def transcribe(self, audio, **opts):
        n = len(audio) / SR
        return iter([SimpleNamespace(start=0.0, end=n, text="hello")]), None


@pytest.fixture
def live(clock):
    t = LiveTranscriber(
        engine_provider=lambda: SimpleNamespace(_model=_Model()),
        samplerate=SR)
    t._running = True          # the tests step the worker by hand
    # These calls are speech over speech by construction; whether the mic
    # hears the call is test_live_mic_bleed's business.
    t._deduper.observe = lambda *a, **k: None
    return t


def _work(t):
    while t._try_drain_one(t._mic) or t._try_drain_one(t._loopback):
        pass


def _call(t, clock, seconds, mic=False, far=False, step=0.5):
    """``seconds`` of a call. The mic always delivers; Windows system
    audio only while the far end plays, and the capture reports the gap
    when it next does."""
    for _ in range(int(seconds / step)):
        clock.now += step
        t.push_audio(_speech(step) if mic else _quiet(step))
        if far:
            gap = clock.now - step - getattr(clock, "far_until", clock.now)
            if gap > 0.5:
                t.skip_loopback(int(gap * SR))
            t.push_loopback(_speech(step))
            clock.far_until = clock.now
        _work(t)


def _starts(t, speaker):
    return [s["start"] for s in t.all_segments() if s["speaker"] == speaker]


# ── Both streams on one clock ───────────────────────────────────────

def test_the_far_end_keeps_its_place_across_a_silence(live, clock):
    _call(live, clock, 4, far=True)
    _call(live, clock, 300, mic=False)
    _call(live, clock, 4, far=True)
    _call(live, clock, 2)

    assert _starts(live, "them")[-1] == pytest.approx(304.0, abs=0.5)


def test_the_copilot_still_reads_the_far_end_after_long_silences(live, clock):
    """Ten exchanges, each a line from both sides and then half a minute
    of the user presenting. Unfixed, the far end is four minutes behind
    by the end and the last 90 seconds hold only the user."""
    for _ in range(10):
        _call(live, clock, 3, far=True)
        _call(live, clock, 27, mic=True)

    recent = live.recent_segments(90.0)

    assert {s["speaker"] for s in recent} == {"you", "them"}
    end = max(s["end"] for s in live.all_segments())
    assert all(s["end"] >= end - 90.0 for s in recent)


def test_a_far_end_that_starts_late_starts_late(live, clock):
    """Nobody has joined yet, so system audio has not begun. Its first
    word is not at 0:00."""
    _call(live, clock, 180, mic=False)
    _call(live, clock, 4, far=True)
    _call(live, clock, 2)
    assert _starts(live, "them")[0] == pytest.approx(180.0, abs=1.0)


def test_a_mic_that_starts_late_starts_late(live, clock):
    """A Bluetooth headset can take seconds to deliver."""
    live.push_loopback(_quiet(0.1))
    clock.now += 5.0
    live.push_audio(_speech(1.0))
    live.push_audio(_quiet(0.5))
    _work(live)
    assert _starts(live, "you") == [pytest.approx(5.0, abs=0.1)]


def test_a_gap_before_the_first_block_is_not_counted_twice(live, clock):
    """The capture opened before the live transcriber did, and saw a
    first block that this never got."""
    live.push_audio(_quiet(0.5))
    clock.now += 60.0
    live.skip_loopback(60 * SR)
    live.push_loopback(_speech(1.0))
    live.push_loopback(_quiet(0.5))
    _work(live)
    assert _starts(live, "them") == [pytest.approx(60.0, abs=0.1)]


def test_the_last_words_before_a_silence_are_shown_at_once(live, clock):
    """Windows sends no trailing silence, so an utterance followed by
    nothing never looked finished and waited for the next one."""
    live.push_loopback(_speech(1.2))
    _work(live)
    assert _starts(live, "them") == []
    clock.now += 1.5
    _work(live)
    assert len(_starts(live, "them")) == 1


def test_a_short_pause_does_not_split_a_sentence():
    buf = _SourceBuffer("them", SR)
    buf.push(_speech(0.3))
    buf.skip(int(0.6 * SR))
    buf.push(_speech(0.4))
    buf.push(_quiet(0.5))
    chunk = buf.try_vad_chunk()
    assert len(chunk.audio) / SR == pytest.approx(1.7, abs=0.1)
    assert buf.try_vad_chunk() is None


def test_fixed_windows_keep_their_time_across_a_gap():
    """The fallback when speech detection is off."""
    buf = _SourceBuffer("them", SR, vad_enabled=False)
    buf.push(_speech(4.0))
    buf.skip(60 * SR)
    buf.push(_speech(15.0))

    first = buf.drain_window()
    assert len(first) / SR == 4.0
    buf.next_window_start += len(first) / SR
    second = buf.drain_window()
    assert len(second) / SR == 15.0
    assert buf.next_window_start == pytest.approx(64.0)


@pytest.mark.parametrize("before_s, gap_s", [
    (2.0, 5.0), (2.03, 4.99), (0.05, 0.02), (1.0, 400.0)])
def test_the_bleed_gate_treats_a_gap_as_silence(before_s, gap_s):
    """Skipping must leave it exactly where the same silence, delivered,
    would have."""
    told, fed = MicBleedGate(SR), MicBleedGate(SR)
    for g in (told, fed):
        g.push_loopback(_speech(before_s))
    told.skip(int(gap_s * SR))
    fed.push_loopback(_quiet(gap_s))
    for g in (told, fed):
        g.push_loopback(_speech(1.0))

    a, b = list(told._frames), list(fed._frames)
    assert len(a) == len(b)
    assert np.allclose(a, b, atol=1e-6)


# ── The capture reports the gaps ────────────────────────────────────

class _Events(list):
    def capture(self, tmp_path):
        cap = ac.AudioCapture(
            mic_device_index=None, output_device_index=None,
            on_chunk=lambda c: None, loopback_wav_path=str(tmp_path / "lb.wav"),
            on_loopback_chunk=lambda c: self.append(("audio", len(c))),
            on_loopback_gap=lambda n: self.append(("gap", n)))
        cap._loopback_sr = SR
        cap._running = True
        return cap


def test_the_windows_reader_reports_a_gap_before_the_audio_after_it(tmp_path):
    from tests.test_loopback_gaps import _QuietThenTalking
    seen = _Events()
    cap = seen.capture(tmp_path)
    cap._pa_stream = _QuietThenTalking(cap, gap_s=1.2)
    cap._loopback_reader_pa()
    assert [kind for kind, _ in seen][:3] == ["audio", "gap", "audio"]
    assert seen[1][1] / SR == pytest.approx(1.2, abs=0.2)


def test_the_mac_writer_reports_a_gap_before_the_audio_after_it(tmp_path):
    seen = _Events()
    cap = seen.capture(tmp_path)
    for item in (np.ones(100, dtype=np.float32), SR * 2,
                 np.ones(100, dtype=np.float32), None):
        cap._loopback_q_putter(item)
    cap._loopback_writer_sd()
    assert seen == [("audio", 100), ("gap", SR * 2), ("audio", 100)]


@pytest.mark.parametrize("src, block", [(48000, 1024), (44100, 1024),
                                        (44100, 480), (16000, 1024)])
def test_an_hour_of_blocks_converts_to_an_hour(src, block):
    """Each block used to be rounded up to whole samples: 7 seconds an
    hour at 48 kHz."""
    r = rs._LiveResampler()
    blocks = 3600 * src // block // 60       # a minute's worth, 60 times
    out = 60 * sum(len(r.convert(np.zeros(block, dtype=np.float32), src, SR))
                   for _ in range(blocks))
    assert out / SR == pytest.approx(60 * blocks * block / src, abs=0.01)


@pytest.fixture
def svc(tmp_path):
    s = rs.RecordingService(
        settings=SimpleNamespace(recordings_dir=str(tmp_path)))
    s._recording = True
    s._capture = SimpleNamespace(loopback_sr=48000)
    s._capture_sr = SR
    return s


def test_the_service_passes_a_gap_on_in_live_samples(svc):
    told = []
    svc._live_transcriber = SimpleNamespace(
        is_running=True, skip_loopback=told.append)
    svc._on_loopback_gap(48000 * 10)
    assert told == [SR * 10]


# ── The mic is ducked only while the far end is playing ─────────────

def _mic_level_heard(svc):
    heard = []
    svc._live_transcriber = SimpleNamespace(
        is_running=True, push_audio=heard.append)
    svc._on_audio_chunk(np.full(1600, 0.4, dtype=np.float32))
    return float(heard[0].max())


def test_the_mic_is_ducked_while_the_far_end_plays(svc):
    svc._loopback_level_ema = 0.3
    svc._last_loopback_chunk_at = datetime.now()
    assert _mic_level_heard(svc) < 0.1


def test_the_mic_is_not_ducked_once_the_far_end_stops(svc):
    """Nothing arrives to bring the level down again, so the user's reply
    was attenuated until the far end next spoke."""
    svc._loopback_level_ema = 0.3
    svc._last_loopback_chunk_at = datetime.now() - timedelta(seconds=3)
    assert _mic_level_heard(svc) == pytest.approx(0.4)


@pytest.mark.parametrize("bad", [
    np.zeros(0, dtype=np.float32),
    np.array([0.1, np.nan, 0.1], dtype=np.float32),
    np.array([0.1, np.inf, 0.1], dtype=np.float32),
])
def test_a_bad_block_does_not_poison_the_level(svc, bad):
    svc._live_transcriber = None
    svc._on_loopback_chunk(np.full(1024, 0.3, dtype=np.float32))
    svc._on_loopback_chunk(bad)
    svc._on_loopback_chunk(np.full(1024, 0.3, dtype=np.float32))
    assert np.isfinite(svc._loopback_level_ema)
    assert svc._loopback_level_ema > 0.1


# ── A worker that cannot fall over ──────────────────────────────────

class _FailsWhileDecoding:
    """faster-whisper returns at once and runs the model as its result is
    iterated; this one breaks there, on the chunks it is told to."""

    def __init__(self, bad):
        self.bad, self.calls = bad, 0

    def transcribe(self, audio, **opts):
        self.calls += 1
        n = self.calls

        def segments():
            yield SimpleNamespace(start=0.0, end=0.5, text=f"line {n}")
            if n in self.bad:
                raise RuntimeError("CUDA failed with error out of memory")
            yield SimpleNamespace(start=0.5, end=1.0, text=f"more {n}")
        return segments(), None


def _run_live(model, pushes):
    t = LiveTranscriber(
        engine_provider=lambda: SimpleNamespace(_model=model), samplerate=SR)
    t.start(SR)
    t._deduper.observe = lambda *a, **k: None
    worker = t._worker
    try:
        for i in range(pushes):
            t.push_audio(_speech(0.8))
            t.push_audio(_quiet(0.6))
            deadline = real_time.monotonic() + 5
            while model.calls <= i and real_time.monotonic() < deadline:
                real_time.sleep(0.02)
        real_time.sleep(0.1)
        return t, worker, worker.is_alive()
    finally:
        t.stop()
        worker.join(5)


def test_a_chunk_that_fails_to_decode_costs_that_chunk():
    model = _FailsWhileDecoding(bad={1})
    t, worker, alive = _run_live(model, pushes=2)
    assert alive, "the live transcript ended with the first bad chunk"
    assert [s["text"] for s in t.all_segments()] == [
        "line 1", "line 2", "more 2"]


def test_an_error_nobody_expected_costs_one_chunk(monkeypatch):
    model = _FailsWhileDecoding(bad=set())
    real = LiveTranscriber._transcribe_window
    seen = {"n": 0}

    def flaky(self, *a, **k):
        seen["n"] += 1
        if seen["n"] == 1:
            model.calls += 1
            raise ValueError("unexpected")
        return real(self, *a, **k)

    monkeypatch.setattr(LiveTranscriber, "_transcribe_window", flaky)
    t, worker, alive = _run_live(model, pushes=2)
    assert alive
    assert len(t.all_segments()) == 2


# ── A worker that falls behind ──────────────────────────────────────

def test_audio_nobody_transcribes_does_not_pile_up():
    """460 MB an hour, per stream, for a worker that had died; and for
    one that is merely slower than real time."""
    buf = _SourceBuffer("you", SR)
    for _ in range(600):
        buf.push(_speech(1.0))
        assert buf._chunk_samples <= MAX_BACKLOG_S * SR
    held = sum(len(c) for r in buf._runs for c in r.chunks)
    assert held == buf._chunk_samples


def test_what_was_shed_still_moved_the_clock():
    buf = _SourceBuffer("you", SR)
    for _ in range(200):
        buf.push(_speech(1.0))
    chunk = buf.try_vad_chunk()
    start = buf.next_window_start + chunk.start_offset_s
    held = (buf._chunk_samples + int(chunk.consumed_s * SR)) / SR
    assert start == pytest.approx(200.0 - held, abs=0.3)
    assert held >= KEEP_BACKLOG_S


def test_shedding_across_gaps_keeps_the_clock():
    buf = _SourceBuffer("them", SR)
    said = 0.0
    for _ in range(30):
        buf.push(_speech(10.0))
        buf.skip(5 * SR)
        said += 15.0
    buf.push(_speech(1.0))
    buf.push(_quiet(0.5))
    last = None
    while (chunk := buf.try_vad_chunk()) is not None:
        last = buf.next_window_start + chunk.start_offset_s
        buf.next_window_start += chunk.consumed_s
    assert last == pytest.approx(said, abs=0.1)


def test_a_chunk_never_grows_with_the_backlog():
    """The further behind, the longer the chunk, the further behind."""
    buf = _SourceBuffer("you", SR)
    for _ in range(60):
        buf.push(_speech(1.0))
    lengths = []
    while (chunk := buf.try_vad_chunk()) is not None:
        lengths.append(len(chunk.audio) / SR)
    assert len(lengths) >= 7
    assert max(lengths) <= VAD_HARD_CEILING_S


def test_capture_is_not_held_up_by_speech_detection(monkeypatch):
    """push() runs in the audio driver's callback for the mic. Waiting
    there makes the driver drop audio from the recording itself."""
    buf = _SourceBuffer("you", SR)
    buf.push(_speech(2.0))
    detecting, finish = threading.Event(), threading.Event()

    def slow(audio, sr):
        detecting.set()
        finish.wait(5)
        return []

    monkeypatch.setattr(lt_mod, "find_utterances", slow)
    worker = threading.Thread(target=buf.try_vad_chunk, daemon=True)
    worker.start()
    assert detecting.wait(5)
    pushed = threading.Event()
    threading.Thread(
        target=lambda: (buf.push(_speech(0.1)), pushed.set()),
        daemon=True).start()
    try:
        assert pushed.wait(1.0), "push() waited for speech detection"
    finally:
        finish.set()
        worker.join(5)


def test_audio_shed_while_it_was_being_analysed_is_not_lost_twice(
        monkeypatch):
    buf = _SourceBuffer("you", SR)
    for _ in range(int(MAX_BACKLOG_S)):
        buf.push(_speech(1.0))
    real = lt_mod.find_utterances

    def shed_meanwhile(audio, sr):
        monkeypatch.setattr(lt_mod, "find_utterances", real)
        buf.push(_speech(1.0))          # over the limit: sheds the front
        return real(audio, sr)

    monkeypatch.setattr(lt_mod, "find_utterances", shed_meanwhile)
    assert buf.try_vad_chunk() is None
    chunk = buf.try_vad_chunk()
    start = buf.next_window_start + chunk.start_offset_s
    assert start == pytest.approx(MAX_BACKLOG_S + 1 - KEEP_BACKLOG_S, abs=0.3)


def test_everything_left_at_stop_is_transcribed_in_its_place(live, clock):
    live.push_audio(_speech(1.5))
    live.push_loopback(_speech(1.5))
    clock.now += 31.5
    live.skip_loopback(30 * SR)
    live.push_loopback(_speech(1.5))
    live._running = False
    live._run()
    assert _starts(live, "you") == [pytest.approx(0.0, abs=0.1)]
    assert _starts(live, "them") == [pytest.approx(0.0, abs=0.1),
                                     pytest.approx(31.5, abs=0.1)]
