"""Speech models that load on a graphics card and then fail on it, and the
small inputs that used to make them wrong."""
import asyncio
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from _app_import import _stub_optional_modules

_stub_optional_modules()

from core import diarization, speaker_embeddings, transcription  # noqa: E402
from core.live_dedup import CrossStreamDeduper, words  # noqa: E402
from core.speaker_roster import head_count, roster_names  # noqa: E402
from core.vad import find_utterances  # noqa: E402


def test_transcription_goes_on_on_the_cpu(monkeypatch, tmp_path):
    made = []

    class Whisper:
        def __init__(self, name, device, compute_type):
            self.device = device
            made.append((name, device))

        def transcribe(self, path, **_):
            def lines():
                if self.device != "cpu":
                    raise RuntimeError("libcublas.so.12 is not found")
                yield SimpleNamespace(start=0, end=1, text=" Hi ", words=None)
            return lines(), None
    monkeypatch.setitem(sys.modules, "faster_whisper",
                        SimpleNamespace(WhisperModel=Whisper))
    monkeypatch.setattr(transcription, "WhisperModel", Whisper, raising=False)
    monkeypatch.setattr(transcription, "_pick_device",
                        lambda: ("cuda", "float16"))
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"x")
    engine = transcription.TranscriptionEngine("base")
    assert asyncio.run(engine.transcribe(str(audio)))[0]["text"] == "Hi"
    assert made == [("base", "cuda"), ("base", "cpu")]
    assert engine.device == "cpu"

    engine._model.transcribe = lambda *a, **k: 1 / 0
    with pytest.raises(RuntimeError, match="Transcription failed"):
        asyncio.run(engine.transcribe(str(audio)))
    assert len(made) == 2, "there is nothing left to fall back to"


def test_diarization_lets_go_of_the_card_before_it_retries(monkeypatch):
    engine = diarization.DiarizationEngine.__new__(
        diarization.DiarizationEngine)
    steps = []

    def run(path):
        steps.append("run")
        if steps.count("run") == 1:
            raise RuntimeError("out of memory")
        return SimpleNamespace(itertracks=lambda yield_label: [])
    engine._run_pipeline = run
    engine._retry_on_cpu = lambda e: steps.append("move") or True
    monkeypatch.setattr(diarization, "cleanup_ml_memory",
                        lambda: steps.append("free"))
    asyncio.run(engine.diarize("a.wav"))
    assert steps[:4] == ["run", "free", "move", "run"]


def test_one_bad_sample_is_not_silence():
    rate = 16000
    t = np.arange(rate) / rate
    talk = (0.2 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    clip = np.concatenate([np.zeros(rate, np.float32), talk,
                           np.zeros(rate, np.float32)])
    spans = find_utterances(clip, rate)
    clip[10] = np.nan
    assert spans and find_utterances(clip, rate) == spans


# ── The same speech on both streams ──────────────────────────────────

def _dedup():
    d = CrossStreamDeduper(clock=lambda: 0.0)
    for i in range(5):
        d.observe("mic", [100 + i], f"filler {i}", -30.0)
        d.observe("them", [200 + i], f"other {i}", -30.0)
    return d


def test_words_of_any_alphabet():
    assert words("Déjà vu, naïve") == ["déjà", "vu", "naïve"]
    assert len(words("Καλημέρα σας, τι κάνετε")) == 4
    assert words("don't stop_it 42") == ["don't", "stop", "it", "42"]


def test_a_few_leaked_words_of_a_long_sentence():
    long = ("we looked at the whole migration plan last week and the "
            "carrier porting is the part that worries me most of all")
    d = _dedup()
    d.observe("them", [1], long, -28.0)
    leak = d.observe("mic", [2], "carrier porting is the part", -50.0)
    assert leak.drop
    # The other way round the sentence is not taken back for its fragment.
    d = _dedup()
    d.observe("them", [1], long, -50.0)
    loud = d.observe("mic", [2], "carrier porting is the part", -28.0)
    assert not loud.drop and loud.retract == []


def test_a_run_of_leaks_does_not_pass_for_normal_speech():
    d = _dedup()
    for i in range(20):
        text = f"sentence number {i} about topic {i * 7} and more"
        d.observe("them", [2 * i], text, -28.0)
        assert d.observe("mic", [2 * i + 1], text, -50.0).drop, i


# ── Who is on the invite ─────────────────────────────────────────────

def test_one_person_written_two_ways_is_one_person():
    invite = ["Jane Doe", "Roe, John [EMEA]", "john.roe@acme.example"]
    assert head_count(invite, organizer="Doe, Jane [EMEA]") == 2
    assert roster_names(invite, "Doe, Jane [EMEA]") == [
        "Doe, Jane [EMEA]", "Roe, John [EMEA]"]
    assert head_count([f"Guest {i}" for i in range(4)]) == 4


def test_a_meeting_room_is_not_a_person():
    assert head_count([
        "Jane Doe", "Boardroom 4 (12 seats)", "conf.room.b@acme.example",
        "Conference Room A <room.a@acme.example>", "John Roe",
        "sales.team@acme.example"]) == 3


# ── Voice prints of the live call ────────────────────────────────────

def test_the_device_setting_covers_voice_prints(monkeypatch, tmp_path):
    tried = []

    class Encoder:
        @staticmethod
        def from_hparams(source, savedir, run_opts):
            tried.append(run_opts["device"])
            if run_opts["device"] == "cuda":
                raise RuntimeError("no kernel")
            return "encoder"
    speaker = SimpleNamespace(EncoderClassifier=Encoder)
    monkeypatch.setitem(sys.modules, "speechbrain", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "speechbrain.inference",
                        SimpleNamespace(speaker=speaker))
    monkeypatch.setitem(sys.modules, "speechbrain.inference.speaker", speaker)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: True)))
    from config import settings
    monkeypatch.setattr(settings, "USER_DATA_DIR", tmp_path)

    def load(device):
        tried.clear()
        monkeypatch.setattr(speaker_embeddings, "_classifier", None)
        monkeypatch.setattr(settings.Settings, "from_env", classmethod(
            lambda cls: SimpleNamespace(diarization_device=device)))
        assert speaker_embeddings._get_classifier() == "encoder"
        return list(tried)
    assert load("cpu") == ["cpu"]
    assert load("auto") == ["cuda", "cpu"]


def test_an_unreadable_file_does_not_take_the_card_away(monkeypatch, tmp_path):
    class Whisper:
        def __init__(self, name, device, compute_type):
            pass

        def transcribe(self, path, **_):
            if path.endswith("bad.wav"):
                raise ValueError("Invalid data found when processing input")
            return [SimpleNamespace(start=0, end=1, text="Hi", words=None)], None
    monkeypatch.setitem(sys.modules, "faster_whisper",
                        SimpleNamespace(WhisperModel=Whisper))
    monkeypatch.setattr(transcription, "WhisperModel", Whisper, raising=False)
    monkeypatch.setattr(transcription, "_pick_device",
                        lambda: ("cuda", "float16"))
    engine = transcription.TranscriptionEngine("base")
    model = engine._model
    for name in ("bad.wav", "good.wav"):
        (tmp_path / name).write_bytes(b"x")
    with pytest.raises(RuntimeError, match="Invalid data"):
        asyncio.run(engine.transcribe(str(tmp_path / "bad.wav")))
    assert asyncio.run(engine.transcribe(str(tmp_path / "good.wav")))
    assert engine.device == "cuda" and engine._model is model


@pytest.mark.parametrize("reply", [
    "yeah i think we can do that", "i think that would be good",
    "i can do the training plan", "we should look at that"])
@pytest.mark.parametrize("replies_on,level", [("mic", -24), ("loopback", -24)])
def test_a_short_reply_is_not_a_leak_of_the_long_sentence(
        replies_on, level, reply):
    """In scattered words the long sentence has nearly all of them."""
    asks_on = "loopback" if replies_on == "mic" else "mic"
    dedup = CrossStreamDeduper(clock=lambda: 0.0)
    for i, topic in enumerate(("budget", "staff", "launch", "risk", "cost",
                               "scope")):
        for source, verb in ((asks_on, "covers"), (replies_on, "lists")):
            dedup.observe(source, [i], f"{topic} {verb} {topic}s {source}", -20)
    dedup.observe(asks_on, [50], (
        "so what i think we should do is move the cutover to the week after "
        "and look at the training plan again if the team can do that and i "
        "think it would be good to have you there for that"), -20)
    assert not dedup.observe(replies_on, [51], reply, level).drop
