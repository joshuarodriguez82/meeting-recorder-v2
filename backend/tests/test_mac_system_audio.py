"""
Native macOS system audio — no BlackHole, any output device.

Field report 2026-09-23: on a Mac the only way to record the other
participants was BlackHole behind a Multi-Output Device, and connecting
Bluetooth headphones switched output straight to them — BlackHole got
silence and the other side went unrecorded, silently. Windows records
any output device directly; macOS 13+ can too, through ScreenCaptureKit.

ScreenCaptureKit itself only exists on a Mac. What is tested here is
everything around it: the decoding of its buffers, when the option is
offered, how a missing permission is reported, and the real capture path
(queue → WAV → live transcript) fed by a stand-in for the Apple side.
"""

from __future__ import annotations

import sys
import time
import types

import numpy as np
import pytest
import soundfile as sf

from tests._app_import import _stub_optional_modules

_stub_optional_modules()

from core import audio_capture as ac  # noqa: E402
from core import mac_system_audio as msa  # noqa: E402
from core.capture_health import (  # noqa: E402
    REASON_DEVICE_UNAVAILABLE, REASON_PERMISSION,
    SYSTEM_AUDIO_UNAVAILABLE,
    classify_open_error,
    live_capture_issue,
    missing_system_audio_warning,
)


# ── Decoding ScreenCaptureKit buffers ───────────────────────────────

def test_planar_stereo_is_downmixed_per_frame():
    """ScreenCaptureKit's layout: all of channel 0, then all of channel 1."""
    left = np.array([1.0, 1.0, 1.0], dtype=np.float32)
    right = np.array([0.0, 0.5, -1.0], dtype=np.float32)
    raw = np.concatenate([left, right]).tobytes()
    mono = msa.decode_float_pcm(raw, frames=3, channels=2,
                                non_interleaved=True)
    assert mono.tolist() == [0.5, 0.75, 0.0]


def test_interleaved_stereo_is_downmixed_per_frame():
    raw = np.array([1.0, 0.0, 1.0, 0.5, 1.0, -1.0],
                   dtype=np.float32).tobytes()
    mono = msa.decode_float_pcm(raw, frames=3, channels=2,
                                non_interleaved=False)
    assert mono.tolist() == [0.5, 0.75, 0.0]


def test_the_layout_flag_matters():
    """Reading planar data as interleaved mixes neighbouring samples of
    ONE channel — audible garbage. The two readings must differ."""
    raw = np.arange(6, dtype=np.float32).tobytes()
    planar = msa.decode_float_pcm(raw, 3, 2, True)
    inter = msa.decode_float_pcm(raw, 3, 2, False)
    assert planar.tolist() != inter.tolist()


def test_a_buffer_that_does_not_match_its_shape_is_not_guessed_at():
    raw = np.ones(5, dtype=np.float32).tobytes()
    assert len(msa.decode_float_pcm(raw, frames=3, channels=2,
                                    non_interleaved=True)) == 5


def test_mono_passes_through():
    raw = np.array([0.1, 0.2], dtype=np.float32).tobytes()
    out = msa.decode_float_pcm(raw, 2, 1, True)
    assert out.tolist() == pytest.approx([0.1, 0.2])


# ── When it is offered ──────────────────────────────────────────────

@pytest.fixture
def fake_bindings(monkeypatch):
    for name in ("ScreenCaptureKit", "CoreMedia"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))


def test_offered_on_macos_13_and_later(fake_bindings):
    assert msa.is_supported("darwin", "13.0")
    assert msa.is_supported("darwin", "15.4.1")


def test_not_offered_on_macos_12(fake_bindings):
    """The app supports macOS 12; ScreenCaptureKit audio starts at 13.
    BlackHole remains the path there."""
    assert not msa.is_supported("darwin", "12.7.4")


def test_not_offered_off_macos(fake_bindings):
    assert not msa.is_supported("win32", "13.0")
    assert not msa.is_supported("linux", "13.0")


def test_not_offered_without_the_bindings(monkeypatch):
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", None)
    assert not msa.is_supported("darwin", "14.0")


def test_an_unreadable_version_is_not_offered(fake_bindings):
    assert not msa.is_supported("darwin", "")
    assert not msa.is_supported("darwin", "garbage")


def test_listed_first_on_a_mac_beside_blackhole(monkeypatch):
    monkeypatch.setattr(ac, "IS_WINDOWS", False)
    monkeypatch.setattr(ac, "_output_cache", None)
    monkeypatch.setattr(msa, "is_supported", lambda *a, **k: True)
    monkeypatch.setattr(ac.sd, "query_devices", lambda *a, **k: [
        {"name": "MacBook Pro Microphone", "max_input_channels": 1,
         "default_samplerate": 48000.0},
        {"name": "BlackHole 2ch", "max_input_channels": 2,
         "default_samplerate": 48000.0},
    ], raising=False)
    names = [d["name"] for d in ac.list_output_devices()]
    assert names == [msa.SYSTEM_AUDIO_NAME, "BlackHole 2ch"]
    assert ac.list_output_devices()[0]["index"] == msa.SYSTEM_AUDIO_INDEX


def test_the_index_cannot_collide_with_a_real_device():
    assert msa.SYSTEM_AUDIO_INDEX < 0


# ── Permission ──────────────────────────────────────────────────────

class _NSError:
    def __init__(self, code, text):
        self._code, self._text = code, text

    def code(self):
        return self._code

    def __str__(self):
        return self._text


def test_a_declined_permission_says_where_to_turn_it_on():
    msg = msa.describe_start_error(_NSError(-3801, "The user declined TCCs"))
    assert "Screen & System Audio Recording" in msg


def test_another_failure_shows_what_macos_said():
    msg = msa.describe_start_error(_NSError(-3802, "Failed to start stream"))
    assert "Failed to start stream" in msg
    assert "Privacy" not in msg


def test_the_live_warning_carries_the_permission_fix():
    assert classify_open_error(msa.PERMISSION_MESSAGE) == REASON_PERMISSION
    issue = live_capture_issue(
        elapsed_s=1.0, mic_silent_for_s=0.1, system_configured=True,
        system_open_error=msa.PERMISSION_MESSAGE, system_silent_for_s=None,
        platform="darwin", grace_s=5.0, dead_after_s=45.0)
    assert issue.code == SYSTEM_AUDIO_UNAVAILABLE
    assert "Screen & System Audio Recording" in issue.message
    assert "Sound settings" not in issue.message


def test_the_session_warning_names_the_permission():
    w = missing_system_audio_warning(
        system_configured=True, system_samples=0,
        system_open_error=msa.PERMISSION_MESSAGE)
    assert "permission" in w


# ── The real capture path, Apple side stood in ──────────────────────

class _FakeScreenCapture:
    """Stands in for ScreenCaptureAudio: delivers mono blocks the way
    its ScreenCaptureKit handler does."""
    fail_with = None
    instances = []

    def __init__(self, on_block, on_stopped=None):
        self.on_block = on_block
        self.on_stopped = on_stopped
        self.stopped = False
        _FakeScreenCapture.instances.append(self)

    def start(self):
        if _FakeScreenCapture.fail_with:
            raise RuntimeError(_FakeScreenCapture.fail_with)

    def stop(self):
        self.stopped = True


@pytest.fixture
def native(monkeypatch):
    _FakeScreenCapture.fail_with = None
    _FakeScreenCapture.instances = []
    monkeypatch.setattr(msa, "ScreenCaptureAudio", _FakeScreenCapture)
    monkeypatch.setattr(ac, "_ACTIVE_CAPTURES", set())
    return _FakeScreenCapture


def test_system_audio_reaches_the_wav_and_the_live_transcript(native,
                                                              tmp_path):
    wav = tmp_path / "_loopback_S.wav"
    teed = []
    cap = ac.AudioCapture(mic_device_index=None,
                          output_device_index=msa.SYSTEM_AUDIO_INDEX,
                          on_chunk=lambda c: None,
                          loopback_wav_path=str(wav),
                          on_loopback_chunk=teed.append)
    cap.start()
    src = native.instances[0]
    block = np.full(4800, 0.25, dtype=np.float32)
    for _ in range(5):
        src.on_block(block)
    time.sleep(0.8)
    cap.stop()

    assert src.stopped
    assert cap.loopback_error is None
    data, sr = sf.read(str(wav), dtype="float32")
    assert sr == msa.SAMPLE_RATE
    assert len(data) == 5 * 4800
    assert sum(len(b) for b in teed) == 5 * 4800
    stats = cap.get_capture_stats()
    assert stats["loopback_samples"] == 5 * 4800
    assert stats["loopback_sr"] == msa.SAMPLE_RATE


def test_a_refused_start_records_mic_only_and_says_why(native, tmp_path):
    native.fail_with = msa.PERMISSION_MESSAGE
    cap = ac.AudioCapture(mic_device_index=None,
                          output_device_index=msa.SYSTEM_AUDIO_INDEX,
                          on_chunk=lambda c: None,
                          loopback_wav_path=str(tmp_path / "lb.wav"))
    cap.start()
    cap.stop()
    assert cap.loopback_error == msa.PERMISSION_MESSAGE
    assert classify_open_error(cap.loopback_error) == REASON_PERMISSION


def test_blackhole_devices_still_take_the_blackhole_path(native,
                                                         monkeypatch):
    called = []
    monkeypatch.setattr(ac, "IS_WINDOWS", False)
    monkeypatch.setattr(ac.AudioCapture, "_start_loopback_macos",
                        lambda self: called.append("blackhole"))
    cap = ac.AudioCapture(mic_device_index=None, output_device_index=4,
                          on_chunk=lambda c: None)
    cap.start()
    cap.stop()
    assert called == ["blackhole"] and native.instances == []


# ── A stream that stops mid-recording ───────────────────────────────
#
# Field data 2026-12-18: ScreenCaptureKit delivered system audio for
# the first 496 s of a 1890 s recording and then stopped delivering.
# The app had passed no delegate, so macOS could not report the stop;
# nothing was logged and the stream was never reopened. The stand-in
# above could not go quiet or report a stop, so no test could see it.

def _wait_for(cond, timeout_s=3.0):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


@pytest.fixture
def quick_watch(monkeypatch):
    monkeypatch.setattr(ac, "NATIVE_STALL_AFTER_S", 0.3)
    monkeypatch.setattr(ac, "NATIVE_RETRY_DELAYS_S", (0.0, 0.2, 0.2))
    monkeypatch.setattr(ac, "NATIVE_WATCH_INTERVAL_S", 0.05)


def _capture(tmp_path, **kw):
    return ac.AudioCapture(mic_device_index=None,
                           output_device_index=msa.SYSTEM_AUDIO_INDEX,
                           on_chunk=lambda c: None,
                           loopback_wav_path=str(tmp_path / "lb.wav"), **kw)


def test_a_stream_that_goes_quiet_is_reopened_and_the_gap_is_silence(
        native, quick_watch, monkeypatch, tmp_path):
    # Longer than the gap filler's own threshold (core/loopback_gaps.py),
    # so the outage is long enough to be written as silence.
    monkeypatch.setattr(ac, "NATIVE_STALL_AFTER_S", 0.7)
    teed = []
    cap = _capture(tmp_path, on_loopback_chunk=teed.append)
    cap.start()
    # 10 ms blocks: the audio delivered is negligible beside the outage,
    # as it is in a real recording.
    block = np.full(480, 0.25, dtype=np.float32)
    first = native.instances[0]
    for _ in range(5):
        first.on_block(block)

    assert _wait_for(lambda: len(native.instances) == 2), \
        "the stream went quiet and was never reopened"
    assert first.stopped
    second = native.instances[1]
    # The stream that was replaced may still deliver: it must not be
    # written a second time beside its replacement.
    first.on_block(np.full(480, 0.9, dtype=np.float32))
    for _ in range(5):
        second.on_block(block)
    time.sleep(0.3)
    cap.stop()

    data, sr = sf.read(str(tmp_path / "lb.wav"), dtype="float32")
    voiced = int(np.count_nonzero(data))
    assert voiced == 10 * 480
    assert not np.any(data > 0.5)
    # The time without audio is in the file as silence, so everything
    # after it still lines up with the microphone.
    assert len(data) - voiced >= int(0.5 * msa.SAMPLE_RATE)
    stats = cap.get_capture_stats()
    assert stats["loopback_restarts"] == 1
    assert stats["loopback_lost_s"] >= 0.7
    assert cap.loopback_error is None
    assert second.stopped


def test_a_stop_reported_by_macos_reopens_without_waiting(
        native, monkeypatch, tmp_path):
    monkeypatch.setattr(ac, "NATIVE_STALL_AFTER_S", 60.0)
    monkeypatch.setattr(ac, "NATIVE_WATCH_INTERVAL_S", 0.05)
    cap = _capture(tmp_path)
    cap.start()
    first = native.instances[0]
    first.on_block(np.zeros(4800, dtype=np.float32))
    first.on_stopped("SCStreamErrorDomain -3821: stopped by the system")
    try:
        assert _wait_for(lambda: len(native.instances) == 2, 1.5)
    finally:
        cap.stop()
    # A token the event log keeps, not the sentence (utils/events.py).
    assert cap.get_capture_stats()["loopback_stop_reason"] == \
        "SCStreamErrorDomain_-3821"


def test_a_reopen_that_fails_says_so_and_keeps_trying(
        native, quick_watch, tmp_path):
    cap = _capture(tmp_path)
    cap.start()
    native.instances[0].on_block(np.zeros(4800, dtype=np.float32))
    native.fail_with = "System audio could not be started: display asleep"
    try:
        assert _wait_for(lambda: cap.loopback_error is not None)
        assert "display asleep" in cap.loopback_error
        native.fail_with = None
        assert _wait_for(lambda: cap._loopback_watch.restarts >= 1)
        # A reopen that reports success has recorded nothing yet. The
        # warning goes when audio is heard, not before.
        assert "display asleep" in cap.loopback_error
        native.instances[-1].on_block(np.zeros(480, dtype=np.float32))
        assert cap.loopback_error is None
    finally:
        cap.stop()


def test_stopping_the_recording_ends_the_watch(native, quick_watch, tmp_path):
    cap = _capture(tmp_path)
    cap.start()
    native.instances[0].on_block(np.zeros(4800, dtype=np.float32))
    cap.stop()
    count = len(native.instances)
    time.sleep(0.6)
    assert len(native.instances) == count
    assert all(i.stopped for i in native.instances)


def test_audio_that_keeps_arriving_is_left_alone(native, quick_watch,
                                                 tmp_path):
    cap = _capture(tmp_path)
    cap.start()
    src = native.instances[0]
    end = time.monotonic() + 0.9
    while time.monotonic() < end:
        src.on_block(np.zeros(480, dtype=np.float32))
        time.sleep(0.05)
    cap.stop()
    assert len(native.instances) == 1
    assert cap.get_capture_stats()["loopback_restarts"] == 0


# ── The PyObjC shell, with Apple's side stood in ────────────────────
#
# ScreenCaptureAudio only runs on a Mac, so nothing above executes its
# start(). These stand-ins have the SHAPE of the calls it makes (class
# and selector names as PyObjC spells them) and nothing else: they
# prove the delegate is built, handed to the stream and wired to
# on_stopped, not that macOS behaves as assumed. That part is only
# verifiable on a Mac.

class _Anything:
    """Accepts any setter or call and returns itself."""
    def __getattr__(self, name):
        return lambda *a, **k: self


class _FakeNSObject:
    def __init_subclass__(cls, protocols=(), **kw):
        super().__init_subclass__(**kw)

    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        return self


class _FakeSCStream:
    last = None

    @classmethod
    def alloc(cls):
        return cls()

    def initWithFilter_configuration_delegate_(self, filt, cfg, delegate):
        self.delegate = delegate
        _FakeSCStream.last = self
        return self

    def addStreamOutput_type_sampleHandlerQueue_error_(self, out, kind,
                                                       queue, err):
        self.output = out
        return True, None

    def startCaptureWithCompletionHandler_(self, done):
        done(None)

    def stopCaptureWithCompletionHandler_(self, done):
        done(None)


class _FakeNSError:
    def domain(self):
        return "com.apple.ScreenCaptureKit.SCStreamErrorDomain"

    def code(self):
        return -3821

    def localizedDescription(self):
        return "The stream was stopped by the system"


@pytest.fixture
def apple(monkeypatch):
    sck = types.ModuleType("ScreenCaptureKit")
    content = types.SimpleNamespace(displays=lambda: [object()])
    sck.SCShareableContent = types.SimpleNamespace(
        getShareableContentWithCompletionHandler_=lambda cb: cb(content,
                                                                None))
    sck.SCStreamConfiguration = _Anything()
    sck.SCContentFilter = _Anything()
    sck.SCStream = _FakeSCStream
    sck.SCStreamOutputTypeAudio = 1
    core_media = types.ModuleType("CoreMedia")
    core_media.CMTimeMake = lambda a, b: (a, b)
    objc = types.ModuleType("objc")
    objc.protocolNamed = lambda name: name
    foundation = types.ModuleType("Foundation")
    foundation.NSObject = _FakeNSObject
    for name, mod in (("ScreenCaptureKit", sck), ("CoreMedia", core_media),
                      ("objc", objc), ("Foundation", foundation)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(msa, "_OUTPUT_CLASS", None)
    monkeypatch.setattr(msa, "_DELEGATE_CLASS", None)
    _FakeSCStream.last = None
    return objc


def test_the_stream_is_given_a_delegate_that_reports_a_stop(apple):
    heard = []
    audio = msa.ScreenCaptureAudio(lambda block: None,
                                   on_stopped=heard.append)
    audio.start()
    delegate = _FakeSCStream.last.delegate
    assert delegate is not None, \
        "without a delegate macOS cannot say that the stream ended"
    delegate.stream_didStopWithError_(_FakeSCStream.last, _FakeNSError())
    assert heard == ["com.apple.ScreenCaptureKit.SCStreamErrorDomain -3821: "
                     "The stream was stopped by the system"]
    audio.stop()


def test_a_delegate_that_cannot_be_built_does_not_cost_the_audio(apple):
    def _refuse(name):
        if name == "SCStreamDelegate":
            raise RuntimeError("protocol not found")
        return name
    apple.protocolNamed = _refuse
    audio = msa.ScreenCaptureAudio(lambda block: None,
                                   on_stopped=lambda reason: None)
    audio.start()                       # must not raise
    assert _FakeSCStream.last.delegate is None
    assert _FakeSCStream.last.output is not None
    audio.stop()


def test_no_delegate_is_built_when_nobody_listens(apple):
    audio = msa.ScreenCaptureAudio(lambda block: None)
    audio.start()
    assert _FakeSCStream.last.delegate is None
    audio.stop()


def test_a_stop_notice_whose_handler_raises_stays_out_of_apples_queue(apple):
    def _boom(reason):
        raise RuntimeError("handler bug")
    audio = msa.ScreenCaptureAudio(lambda block: None, on_stopped=_boom)
    audio.start()
    _FakeSCStream.last.delegate.stream_didStopWithError_(
        _FakeSCStream.last, _FakeNSError())     # must not raise
    audio.stop()


def test_a_stop_with_no_error_object_still_has_a_reason():
    assert msa.describe_stop_error(None) == "stopped by the system"
    assert msa.describe_stop_error("plain text") == "plain text"


def test_the_delegate_class_loads_the_framework_itself(apple, monkeypatch):
    """objc.protocolNamed("SCStreamDelegate") raises until the framework
    module has been imported (macOS check 2026-12-18)."""
    loaded = []
    real_import = __import__

    def _spy(name, *a, **k):
        if name == "ScreenCaptureKit":
            loaded.append(name)
        return real_import(name, *a, **k)

    monkeypatch.setattr("builtins.__import__", _spy)
    msa._delegate_class()
    assert loaded, "the delegate class must import ScreenCaptureKit"


def test_a_stream_opened_while_the_recording_stops_writes_nothing(
        native, quick_watch, tmp_path):
    """stop() cannot see a stream a reopen is still opening. Its blocks
    must not reach the queue after the writer has been told to close."""
    cap = _capture(tmp_path)
    cap.start()
    first = native.instances[0]
    first.on_block(np.zeros(480, dtype=np.float32))
    cap.stop()
    before = cap.get_capture_stats()["loopback_samples"]
    first.on_block(np.full(480, 0.5, dtype=np.float32))
    assert cap.get_capture_stats()["loopback_samples"] == before


# ── A buffer with nothing in it, and a start that never answers ─────

class _CoreMedia:
    """CMSampleBuffer calls as PyObjC spells them; the copy returns
    (OSStatus, bytes)."""
    def __init__(self, frames=480, data=b"", status=0, block=object()):
        self.frames, self.data = frames, data
        self.status, self.block = status, block

    def CMSampleBufferGetNumSamples(self, sbuf):
        return self.frames

    def CMSampleBufferGetDataBuffer(self, sbuf):
        return self.block

    def CMBlockBufferGetDataLength(self, block):
        return len(self.data)

    def CMBlockBufferCopyDataBytes(self, block, offset, length, out):
        return self.status, self.data


@pytest.mark.parametrize("cm", [
    _CoreMedia(frames=0),
    _CoreMedia(block=None),
    _CoreMedia(data=b""),
], ids=["no-frames", "no-data-buffer", "no-bytes"])
def test_a_buffer_without_audio_is_empty_not_an_error(cm):
    assert len(msa._sample_buffer_to_mono(cm, object())) == 0


def test_a_buffer_that_could_not_be_copied_is_an_error():
    pcm = np.zeros(960, dtype=np.float32).tobytes()
    with pytest.raises(RuntimeError, match="-12700"):
        msa._sample_buffer_to_mono(
            _CoreMedia(data=pcm, status=-12700), object())


def test_empty_buffers_do_not_count_as_system_audio(apple, monkeypatch):
    """They used to reset the stall watch and reach the level meter,
    where the mean of nothing is NaN."""
    blocks = []
    audio = msa.ScreenCaptureAudio(blocks.append)
    audio.start()
    out = _FakeSCStream.last.output
    monkeypatch.setattr(msa, "_sample_buffer_to_mono",
                        lambda cm, sbuf: np.zeros(sbuf, dtype=np.float32))
    out.stream_didOutputSampleBuffer_ofType_(None, 0, 1)
    out.stream_didOutputSampleBuffer_ofType_(None, 480, 1)
    assert [len(b) for b in blocks] == [480]
    audio.stop()


def _slow_stream(monkeypatch):
    """A stream whose start is confirmed only when the test says so."""
    calls = {"stopped": 0}
    monkeypatch.setattr(
        _FakeSCStream, "startCaptureWithCompletionHandler_",
        lambda self, done: calls.__setitem__("confirm", done))

    def _stop(self, done):
        calls["stopped"] += 1
        done(None)
    monkeypatch.setattr(_FakeSCStream,
                        "stopCaptureWithCompletionHandler_", _stop)
    return calls


def test_a_start_that_never_answers_leaves_nothing_running(apple,
                                                           monkeypatch):
    calls = _slow_stream(monkeypatch)
    heard, blocks = [], []
    audio = msa.ScreenCaptureAudio(blocks.append, on_stopped=heard.append)
    with pytest.raises(RuntimeError, match="did not answer in time"):
        audio.start(timeout_s=0.05)
    assert calls["stopped"] == 1

    stream = _FakeSCStream.last
    calls["confirm"](None)              # it starts after all
    assert calls["stopped"] == 2
    monkeypatch.setattr(msa, "_sample_buffer_to_mono",
                        lambda cm, sbuf: np.ones(480, dtype=np.float32))
    stream.output.stream_didOutputSampleBuffer_ofType_(stream, object(), 1)
    stream.delegate.stream_didStopWithError_(stream, _FakeNSError())
    assert blocks == [] and heard == []


def test_a_late_stream_does_not_hide_that_nothing_was_recorded(native,
                                                               tmp_path):
    """The session warning asks whether any system audio arrived. Blocks
    from a stream nobody was writing used to answer yes."""
    native.fail_with = "System audio could not be started: macOS did not " \
                       "answer in time"
    cap = _capture(tmp_path)
    cap.start()
    native.instances[0].on_block(np.ones(480, dtype=np.float32))
    assert cap.get_capture_stats()["loopback_samples"] == 0
    assert "did not answer in time" in cap.loopback_error
    cap.stop()


def test_a_stream_that_is_told_to_stop_is_no_longer_listened_to(
        apple, monkeypatch):
    blocks = []
    audio = msa.ScreenCaptureAudio(blocks.append)
    audio.start()
    stream = _FakeSCStream.last
    monkeypatch.setattr(_FakeSCStream, "stopCaptureWithCompletionHandler_",
                        lambda self, done: None)        # never confirmed
    monkeypatch.setattr(msa, "_sample_buffer_to_mono",
                        lambda cm, sbuf: np.ones(480, dtype=np.float32))
    output = stream.output
    audio.stop(timeout_s=0.05)
    output.stream_didOutputSampleBuffer_ofType_(stream, object(), 1)
    assert blocks == []


# ── System audio that ends mid-recording on the other paths ─────────

def test_a_windows_stream_that_ends_is_reported(monkeypatch, tmp_path):
    class _Gone:
        reads = 0

        def is_active(self):
            return True

        def read(self, n, exception_on_overflow=False):
            _Gone.reads += 1
            if _Gone.reads > 3:
                raise OSError("[Errno -9999] Unanticipated host error")
            return np.zeros(n, dtype=np.float32).tobytes()

    cap = _capture(tmp_path)
    cap._running = True
    cap._pa_stream = _Gone()
    cap._loopback_reader_pa()
    assert "Unanticipated host error" in cap.loopback_error
    assert classify_open_error(cap.loopback_error) == \
        REASON_DEVICE_UNAVAILABLE
    cap._loopback_ended_at -= 60
    assert cap.get_capture_stats()["loopback_lost_s"] >= 60


def test_our_own_stop_is_not_reported_as_a_loss(tmp_path):
    cap = _capture(tmp_path)

    class _Closing:
        def is_active(self):
            return True

        def read(self, n, exception_on_overflow=False):
            cap._running = False
            cap._pa_stream = None
            raise OSError("Stream closed")

    cap._running = True
    cap._pa_stream = _Closing()
    cap._loopback_reader_pa()
    assert cap.loopback_error is None
    assert cap.get_capture_stats()["loopback_lost_s"] == 0.0


def test_a_virtual_device_that_goes_quiet_is_counted_as_lost(tmp_path):
    from core.system_audio_watch import StreamWatch
    cap = _capture(tmp_path)
    cap._loopback_watch = StreamWatch(time.monotonic())
    cap._loopback_callback_sd(np.zeros((480, 2), dtype=np.float32), 480,
                              None, None)
    assert cap.get_capture_stats()["loopback_lost_s"] == 0.0
    cap._loopback_watch._last_block_at -= 90
    assert cap.get_capture_stats()["loopback_lost_s"] >= 90
