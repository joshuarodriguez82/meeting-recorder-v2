"""Audio dropped by a full loopback queue must be counted, not silent.

`_loopback_q_putter` drops the oldest item when the queue is full so a
slow writer can never block the audio callback. The dropped audio is
lost, so it is counted, and its length is written as silence: without
that, everything after it sat earlier in the recording than it was said.

Pinned here:
  - the counter starts at zero and appears in get_capture_stats();
  - a drop is counted, and the file keeps its length;
  - a count of silence, or the end marker, is never lost;
  - the drop path never raises into the audio callback, because raising
    there ends the stream mid-meeting.
"""

from __future__ import annotations

import queue
import sys
import types
from types import SimpleNamespace

import numpy as np
import soundfile as sf


def _load_capture_module():
    """Import core.audio_capture with its hardware deps stubbed.

    The module imports sounddevice/numpy at module scope; CI installs
    numpy but not sounddevice, and we only exercise pure queue logic.
    """
    if "sounddevice" not in sys.modules:
        sd = types.ModuleType("sounddevice")
        sd.query_devices = lambda *a, **k: []
        sd.query_hostapis = lambda *a, **k: []
        sd.default = SimpleNamespace(device=(None, None))
        sys.modules["sounddevice"] = sd
    import core.audio_capture as ac
    return ac


def _capture(ac, wav=None, maxsize=1024):
    cap = ac.AudioCapture(mic_device_index=None, output_device_index=None,
                          on_chunk=lambda c: None,
                          loopback_wav_path=str(wav) if wav else None)
    cap._loopback_queue = queue.Queue(maxsize=maxsize)
    return cap


def _block(value, n=480):
    return np.full(n, value, dtype=np.float32)


def test_drop_counter_is_reported_in_capture_stats():
    ac = _load_capture_module()
    cap = ac.AudioCapture.__new__(ac.AudioCapture)
    cap._mic_samples = cap._loopback_samples = 0
    cap._mic_overflows = cap._loopback_overflows = 0
    cap._loopback_drops = 0
    cap._loopback_sr = 48000
    cap.actual_sr = 48000
    cap.mic_start_monotonic = cap.loopback_start_monotonic = None
    stats = cap.get_capture_stats()
    assert "loopback_drops" in stats
    assert stats["loopback_drops"] == 0


def test_a_dropped_block_is_counted_and_keeps_its_place(tmp_path):
    """Five blocks into a queue of three: two are lost, and the file is
    still five blocks long with the surviving ones where they belong."""
    ac = _load_capture_module()
    wav = tmp_path / "lb.wav"
    cap = _capture(ac, wav, maxsize=3)
    for i in range(1, 6):
        cap._loopback_q_putter(_block(i / 10))
    assert cap._loopback_drops == 2
    cap._loopback_queue.maxsize = 0         # the writer catches up
    cap._loopback_q_putter(None)
    cap._loopback_writer_sd()

    data, _sr = sf.read(str(wav), dtype="float32")
    assert len(data) == 5 * 480
    np.testing.assert_allclose(data[::480], [0, 0, 0.3, 0.4, 0.5], atol=1e-6)


def test_silence_pushed_out_of_a_full_queue_is_still_written(tmp_path):
    ac = _load_capture_module()
    wav = tmp_path / "lb.wav"
    cap = _capture(ac, wav, maxsize=1)
    cap._loopback_q_putter(48_000)          # one second of silence
    cap._loopback_q_putter(_block(0.5))
    assert cap._loopback_drops == 0, "silence is not audio that was lost"
    cap._loopback_queue.maxsize = 0
    cap._loopback_q_putter(None)
    cap._loopback_writer_sd()
    data, _sr = sf.read(str(wav), dtype="float32")
    assert len(data) == 48_000 + 480
    assert data[-1] == 0.5 and data[0] == 0.0


def test_the_end_marker_gets_into_a_full_queue(tmp_path):
    ac = _load_capture_module()
    wav = tmp_path / "lb.wav"
    cap = _capture(ac, wav, maxsize=2)
    for i in (1, 2):
        cap._loopback_q_putter(_block(i / 10))
    cap._loopback_q_putter(None)
    cap._loopback_writer_sd()               # must return
    assert len(sf.read(str(wav))[0]) == 2 * 480


def test_what_is_queued_when_the_recording_stops_is_written(tmp_path):
    """stop() clears _running first. The writer used to leave on that,
    with up to twenty seconds of the call still in the queue."""
    ac = _load_capture_module()
    wav = tmp_path / "lb.wav"
    cap = _capture(ac, wav)
    for _ in range(50):
        cap._loopback_q_putter(_block(0.25))
    cap._running = False
    cap._loopback_q_putter(None)
    cap._loopback_writer_sd()
    assert len(sf.read(str(wav))[0]) == 50 * 480


def test_the_drop_path_never_raises_into_the_audio_callback():
    """Another thread can empty or refill the queue at any point."""
    ac = _load_capture_module()

    class _Contended:
        def put_nowait(self, item):
            raise queue.Full

        def get_nowait(self):
            raise queue.Empty

    cap = _capture(ac)
    cap._loopback_queue = _Contended()
    cap._loopback_q_putter(_block(0.1))     # must not raise
    assert cap._loopback_drops == 1
    assert cap._shed_samples == 480
