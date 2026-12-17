"""The batch fingerprint readers hand ECAPA 16 kHz audio whatever rate
the file is at. Recordings are finalised at 16 kHz; an imported .wav is
copied as-is, so a 48 kHz file used to be read as if it were 16 kHz.

CI installs no torch, so torchaudio is stubbed: these tests pin which
rate is asked for, not the resampling maths.
"""

from __future__ import annotations

import sys
import types

import pytest

from core import speaker_embeddings as se


@pytest.fixture
def fake_torchaudio(monkeypatch):
    calls = []
    mod = types.ModuleType("torchaudio")
    functional = types.ModuleType("torchaudio.functional")

    def resample(chunk, orig_freq, new_freq):
        calls.append((orig_freq, new_freq))
        return ("resampled", chunk)

    functional.resample = resample
    mod.functional = functional
    monkeypatch.setitem(sys.modules, "torchaudio", mod)
    monkeypatch.setitem(sys.modules, "torchaudio.functional", functional)
    return calls


def test_a_16khz_span_is_passed_through_untouched(fake_torchaudio):
    chunk = object()
    assert se._at_ecapa_rate(chunk, 16000) is chunk
    assert fake_torchaudio == []


@pytest.mark.parametrize("fs", [44100, 48000, 8000])
def test_any_other_rate_is_resampled_to_16khz(fake_torchaudio, fs):
    chunk = object()
    assert se._at_ecapa_rate(chunk, fs) == ("resampled", chunk)
    assert fake_torchaudio == [(fs, se.ECAPA_SAMPLE_RATE)]
    assert se.ECAPA_SAMPLE_RATE == 16000


def test_a_failed_resample_drops_the_span_rather_than_mis_rating_it(monkeypatch):
    mod = types.ModuleType("torchaudio")
    functional = types.ModuleType("torchaudio.functional")

    def boom(*_a, **_k):
        raise RuntimeError("no kernel")

    functional.resample = boom
    mod.functional = functional
    monkeypatch.setitem(sys.modules, "torchaudio", mod)
    assert se._at_ecapa_rate(object(), 48000) is None


def test_both_batch_readers_route_through_the_guard():
    """extract_speaker_centroids and extract_turn_embeddings each build
    their own span reader; both must return through the guard."""
    import inspect
    src = inspect.getsource(se)
    assert src.count("return _at_ecapa_rate(chunk, fs)") == 2
