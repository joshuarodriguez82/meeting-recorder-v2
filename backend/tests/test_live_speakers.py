"""
core/live_speakers.py — LiveSpeakerTracker.

Field report 2026-08-10 (Zoom notetaker parity): splits the live
"them" bucket into distinct Speaker N labels. Tested entirely with a
fake embed_fn (fixed vectors keyed by a marker sample in the fake pcm)
— speechbrain/torch are not importable in the CI venv (AGENTS.md), and
LiveSpeakerTracker is designed to need only an injected callable, never
a real ML import.

Field report 2026-08-11 (live speaker OVER-splitting) rewrote the
threshold expectations in this file. On a real 2-person call, one
continuous speaker was labelled SPEAKER 1/2/3/4/5/6/7/9 — a new
identity every few seconds — and a female speaker was labelled with a
male colleague's saved name. The tests below now pin the corrected
behavior:

  * matching is EASY (0.55) so the same voice merges through
    embedding jitter on short clips;
  * creating is HARD — a separate, much lower "clearly different"
    threshold (0.40) AND a 2.5s duration floor, both required;
  * a real NAME needs 0.88 similarity AND 2.5s, because a confidently
    wrong name is the worst failure this feature has.

December 2026 changed what happens when the tracker is NOT sure:

  * a clearly new voice is a candidate until a second clip confirms it
    (probation), so one bad clip can no longer create a person;
  * an ambiguous clip, a clip too short to found anyone on, a new voice
    past the cap, and a chunk holding two voices all come back None
    ("Them") instead of the nearest speaker's label, and nothing learns
    from them;
  * the cap can be set per meeting from the invite's head-count.

The `_clip` default duration is 3.0s (above MIN_NEW_SPEAKER_SECONDS)
so tests that aren't ABOUT the duration gate read cleanly; tests that
exercise the gate pass an explicit short duration.
"""

from __future__ import annotations

import numpy as np
import pytest

from core.live_speakers import (
    MATCH_THRESHOLD,
    MAX_LIVE_SPEAKERS,
    MIN_NEW_SPEAKER_SECONDS,
    NEW_SPEAKER_THRESHOLD,
    PROBATION_CLIPS,
    PROFILE_NAME_THRESHOLD,
    PURITY_CHECK_SECONDS,
    LiveSpeakerTracker,
)

SR = 16000


def _clip(marker: float, duration_s: float = 3.0) -> np.ndarray:
    """A fake "utterance" — every sample equal to `marker`, so a fake
    embed_fn can identify which voice it's supposed to represent purely
    from the array contents, without any real signal processing.

    Default is 3.0s: long enough to clear MIN_NEW_SPEAKER_SECONDS, so a
    test only has to think about duration when duration is the point.
    """
    return np.full(int(duration_s * SR), marker, dtype=np.float32)


def _make_embed_fn(vectors: dict):
    """vectors: {marker: embedding}. Returns None for unknown markers,
    mimicking a real encoder's degenerate-input path."""

    def _embed(pcm, samplerate):
        if len(pcm) == 0:
            return None
        marker = round(float(pcm[0]), 3)
        return vectors.get(marker)

    return _embed


def _unit(v) -> np.ndarray:
    a = np.asarray(v, dtype=np.float32)
    return a / float(np.linalg.norm(a))


VEC_A = np.array([1.0, 0.0, 0.0], dtype=np.float32)
VEC_B = np.array([0.0, 1.0, 0.0], dtype=np.float32)
VEC_A_NEAR = np.array([0.98, 0.2, 0.0], dtype=np.float32)  # cos-sim > 0.9 to A


def test_threshold_constants_encode_the_merge_bias():
    """The whole 2026-08-11 fix is that these are SEPARATE numbers and
    that creating is strictly harder than matching. Pin it so a future
    'simplification' back to one threshold fails loudly here."""
    assert NEW_SPEAKER_THRESHOLD < MATCH_THRESHOLD
    # The old single threshold was 0.75; matching must now be far more
    # forgiving than that or short-clip jitter re-splits voices.
    assert MATCH_THRESHOLD <= 0.6
    # Naming must be far STRICTER than matching, and stricter than the
    # post-stop profile default (0.75).
    assert PROFILE_NAME_THRESHOLD >= 0.85
    # A new identity needs materially more audio than the bare
    # embed-at-all floor of 1.0s.
    assert MIN_NEW_SPEAKER_SECONDS >= 2.0


def _found(tracker, marker, duration_s=3.0):
    """Create a speaker the only way one can now be created: a clearly
    new voice heard twice. Returns the label the second clip got."""
    first = tracker.assign(_clip(marker, duration_s), SR)
    assert first is None, "a single clip must never create a speaker"
    return tracker.assign(_clip(marker, duration_s), SR)


def _two_voice_clip(first_marker, second_marker, duration_s=6.0):
    """A chunk whose first half is one voice and second half another,
    the shape a quick back-and-forth produces. The fake embed_fn reads
    pcm[0], so a whole-chunk embedding sees only the FIRST voice: that
    is the blend being mistaken for one person."""
    n = int(duration_s * SR)
    pcm = np.full(n, first_marker, dtype=np.float32)
    pcm[n // 2:] = second_marker
    return pcm


# ── Fix 1: over-splitting ────────────────────────────────────────────


def test_one_jittery_voice_over_many_short_clips_stays_one_speaker():
    """REGRESSION TEST for field report 2026-08-11.

    The reported bug: a single continuous speaker on a 2-person call
    came out as SPEAKER 1, 2, 3, 4, 5, 6, 7 and 9. The mechanism was
    embedding jitter on short VAD-sized clips repeatedly dipping under
    the old 0.75 threshold, and every dip minting a new identity.

    Here: 12 clips of ONE voice, each a slightly rotated version of the
    same underlying vector. The tracker must end with exactly ONE
    speaker, and every label it does show must be that speaker.
    """
    rng = np.random.default_rng(20260811)
    base = _unit([1.0, 0.0, 0.0])
    vectors = {}
    for i in range(12):
        jitter = rng.normal(0.0, 0.35, size=3).astype(np.float32)
        jitter[0] = abs(jitter[0]) * 0.05   # keep it the SAME voice
        vectors[float(i)] = _unit(base + jitter)

    assert any(float(np.dot(v, base)) < 0.75 for v in vectors.values())

    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vectors))
    labels = [tracker.assign(_clip(float(i)), SR) for i in range(12)]

    assert tracker.speaker_count == 1, (
        f"one voice split into {tracker.speaker_count} identities: "
        f"{sorted(set(labels) - {None})}")
    assert set(labels) - {None} == {"Speaker 1"}


def test_a_single_clip_never_creates_a_speaker():
    """Probation. One clearly-new clip used to create "Speaker N" for
    the rest of the call; a laugh or a burst of crosstalk was enough."""
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({1.0: VEC_A}))
    assert tracker.assign(_clip(1.0), SR) is None
    assert tracker.speaker_count == 0
    assert tracker.assign(_clip(1.0), SR) == "Speaker 1"
    assert tracker.speaker_count == 1


def test_a_one_off_voice_never_becomes_a_speaker():
    """A clearly new voice heard once, then never again within the
    probation window, expires without ever being shown as a person."""
    vectors = {1.0: VEC_A, 2.0: VEC_B, 3.0: VEC_A_NEAR}
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vectors))
    _found(tracker, 1.0)
    assert tracker.assign(_clip(2.0), SR) is None      # B: candidate only
    for _ in range(PROBATION_CLIPS + 1):
        tracker.assign(_clip(3.0), SR)                 # A keeps talking
    assert tracker.assign(_clip(2.0), SR) is None      # B again: too late
    assert tracker.speaker_count == 1
    assert tracker.stats()["candidates_expired"] >= 1


def test_same_voice_twice_gets_same_label():
    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_A_NEAR}))
    assert _found(tracker, 1.0) == "Speaker 1"
    assert tracker.assign(_clip(2.0), SR) == "Speaker 1"
    assert tracker.speaker_count == 1


def test_clearly_different_voice_still_gets_new_label():
    """Biasing toward merging must not collapse everyone into one
    label: an orthogonal voice heard twice earns its own identity."""
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_B}))
    l1 = _found(tracker, 1.0)
    l2 = _found(tracker, 2.0)
    assert l1 != l2
    assert tracker.speaker_count == 2


def test_ambiguous_similarity_is_left_unlabelled_and_learns_nothing():
    """The band BETWEEN the two thresholds is where the field report's
    phantom speakers came from, and handing it the nearest label is how
    one person's words appeared under another's name. It must neither
    create a speaker nor borrow one's label nor move their centroid."""
    ambiguous = _unit([0.47, 0.883, 0.0])
    sim = float(np.dot(ambiguous, VEC_A))
    assert NEW_SPEAKER_THRESHOLD < sim < MATCH_THRESHOLD

    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: ambiguous}))
    _found(tracker, 1.0)
    before = tracker._centroids[0].copy()
    assert tracker.assign(_clip(2.0, duration_s=8.0), SR) is None
    assert tracker.speaker_count == 1
    assert np.allclose(tracker._centroids[0], before)


def test_short_clip_never_creates_a_new_speaker_even_when_clearly_different():
    """Both gates are required. Unmistakably a different voice, but
    under MIN_NEW_SPEAKER_SECONDS: unlabelled, nothing created, and NOT
    given the existing speaker's label."""
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_B}))
    _found(tracker, 1.0)
    assert tracker.assign(_clip(2.0, duration_s=1.8), SR) is None
    assert tracker.speaker_count == 1
    assert _found(tracker, 2.0) == "Speaker 2"


def test_sub_one_second_utterance_reuses_previous_speaker():
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_B}))
    l1 = _found(tracker, 1.0)
    # Under the 1.0s floor: never embedded, never creates, keeps the
    # current speaker (a "yeah" mid-turn).
    assert tracker.assign(_clip(2.0, duration_s=0.4), SR) == l1
    assert tracker.speaker_count == 1


def test_first_utterances_too_short_are_unlabelled_without_a_centroid():
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({1.0: VEC_A}))
    assert tracker.assign(_clip(1.0, duration_s=0.2), SR) is None
    assert tracker.assign(_clip(1.0, duration_s=1.5), SR) is None
    assert tracker.speaker_count == 0
    assert _found(tracker, 1.0) == "Speaker 1"
    assert tracker.speaker_count == 1


def test_previous_speaker_wins_a_near_tie():
    """Stickiness: a near-tie between two centroids resolves toward
    whoever was already talking rather than flipping the label."""
    v_a = _unit([1.0, 0.0, 0.0])
    v_b = _unit([0.0, 1.0, 0.0])
    # Between A and B but above the match bar for both after training.
    tie = _unit([0.70, 0.72, 0.0])
    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: v_a, 2.0: v_b, 3.0: tie}),
        consolidate_threshold=0.99)
    _found(tracker, 2.0)                  # Speaker 1 = voice B
    a_label = _found(tracker, 1.0)        # Speaker 2 = voice A
    assert tracker.speaker_count == 2
    assert tracker.assign(_clip(3.0), SR) == a_label
    assert tracker.speaker_count == 2


def test_centroid_updates_move_toward_repeated_samples():
    drift_vec = np.array([0.6, 0.8, 0.0], dtype=np.float32)  # cos(A, drift) = 0.6
    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: drift_vec}),
        match_threshold=0.5,
    )
    _found(tracker, 1.0)
    centroid_before = tracker._centroids[0].copy()
    for _ in range(5):
        tracker.assign(_clip(2.0), SR)
    sim_before = float(np.dot(centroid_before, drift_vec))
    sim_after = float(np.dot(tracker._centroids[0], drift_vec))
    assert sim_after > sim_before
    assert tracker.speaker_count == 1


def test_speaker_cap_is_respected():
    vectors = {}
    for i in range(12):
        v = np.zeros(12, dtype=np.float32)
        v[i] = 1.0
        vectors[float(i)] = v
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vectors), max_speakers=3)
    for i in range(12):
        tracker.assign(_clip(float(i)), SR)
        tracker.assign(_clip(float(i)), SR)
    assert tracker.speaker_count == 3


def test_at_the_cap_a_new_voice_is_unlabelled_not_given_someone_elses_label():
    """At the cap a clearly different voice is, by definition, none of
    the tracked people. It used to be folded into the nearest of them,
    which put its words under the wrong person."""
    vectors = {}
    for i in range(4):
        v = np.zeros(4, dtype=np.float32)
        v[i] = 1.0
        vectors[float(i)] = v
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vectors), max_speakers=2)
    _found(tracker, 0.0)
    _found(tracker, 1.0)
    assert tracker.speaker_count == 2
    assert tracker.assign(_clip(2.0, duration_s=8.0), SR) is None
    assert tracker.assign(_clip(2.0, duration_s=3.0), SR) is None
    assert tracker.speaker_count == 2


def test_the_meeting_cap_replaces_the_default_and_reset_restores_it():
    vectors = {float(i): np.eye(8, dtype=np.float32)[i] for i in range(8)}
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vectors))
    assert tracker.stats()["max_speakers"] == MAX_LIVE_SPEAKERS
    tracker.set_max_speakers(2)          # a three-person invite
    for i in range(5):
        _ = tracker.assign(_clip(float(i)), SR)
        _ = tracker.assign(_clip(float(i)), SR)
    assert tracker.speaker_count == 2
    tracker.reset()
    assert tracker.stats()["max_speakers"] == MAX_LIVE_SPEAKERS


def test_default_cap_is_meeting_sized():
    assert MAX_LIVE_SPEAKERS <= 6


# ── Mixed-speaker chunks ─────────────────────────────────────────────


def test_a_chunk_holding_two_voices_is_unlabelled_and_learns_nothing():
    """A quick back-and-forth puts two people in one chunk. Its one
    label is wrong for half of it, and learning from it drags a centroid
    toward the other person."""
    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_B}))
    _found(tracker, 1.0)
    before = tracker._centroids[0].copy()
    mixed = _two_voice_clip(1.0, 2.0, duration_s=PURITY_CHECK_SECONDS + 2)
    assert tracker.assign(mixed, SR) is None
    assert np.allclose(tracker._centroids[0], before)
    assert tracker.speaker_count == 1
    assert tracker.stats()["mixed"] == 1


def test_a_long_chunk_of_one_voice_is_labelled_normally():
    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_A_NEAR}))
    label = _found(tracker, 1.0)
    same = _two_voice_clip(1.0, 2.0, duration_s=PURITY_CHECK_SECONDS + 2)
    assert tracker.assign(same, SR) == label
    assert tracker.stats()["mixed"] == 0


# ── Fix 2: wrong names from profile matching ─────────────────────────


def test_known_profile_match_returns_real_name_immediately():
    def _profile_lookup(embedding):
        if float(np.dot(embedding, VEC_A)) > 0.9:
            return "Jane Roe", 0.91
        return None

    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A}),
        profile_lookup=_profile_lookup,
    )
    assert tracker.assign(_clip(1.0), SR) == "Jane Roe"
    assert tracker.speaker_count == 1
    assert tracker.drain_relabels() == []


def test_a_name_is_withheld_when_the_meeting_is_full(caplog):
    """A known voice is held to the same head-count as a numbered one:
    a name must not open a seat the invite does not have. The log must
    give the real reason (the cap), not claim the match fell short of
    the naming bar it actually cleared."""
    def _profile_lookup(embedding):
        if float(np.dot(embedding, VEC_B)) > 0.9:
            return "Jane Roe", 0.95
        return None

    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_B}),
        profile_lookup=_profile_lookup, max_speakers=1)
    _found(tracker, 1.0)
    with caplog.at_level("DEBUG", logger="core.live_speakers"):
        assert tracker.assign(_clip(2.0), SR) != "Jane Roe"
    assert tracker.speaker_count == 1
    assert "name withheld" in caplog.text
    assert "below the live naming bar" not in caplog.text


def test_profile_match_below_the_live_naming_bar_yields_speaker_n():
    """Field report 2026-08-11: a FEMALE speaker was labelled "JOHN
    DOE". 0.80 must NOT be enough to name from one clip."""
    def _profile_lookup(embedding):
        return "John Doe", 0.80

    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A}),
        profile_lookup=_profile_lookup,
    )
    assert tracker.assign(_clip(1.0), SR) is None
    assert tracker.assign(_clip(1.0), SR) == "Speaker 1"
    assert tracker.speaker_count == 1


def test_short_clip_never_yields_a_name_even_at_perfect_similarity():
    calls = []

    def _profile_lookup(embedding):
        calls.append(1)
        return "John Doe", 0.99

    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A}),
        profile_lookup=_profile_lookup,
    )
    label = tracker.assign(_clip(1.0, duration_s=1.2), SR)
    assert label is None
    assert calls == []
    assert tracker.speaker_count == 0


def test_profile_lookup_without_a_usable_similarity_does_not_name():
    def _profile_lookup(embedding):
        return "John Doe", None  # type: ignore[return-value]

    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A}),
        profile_lookup=_profile_lookup,
    )
    assert _found(tracker, 1.0) == "Speaker 1"


# ── Degradation / lifecycle ──────────────────────────────────────────


def test_embed_failure_degrades_to_previous_label_without_raising():
    def _flaky_embed(pcm, samplerate):
        raise RuntimeError("boom")

    tracker = LiveSpeakerTracker(embed_fn=_flaky_embed)
    assert tracker.assign(_clip(1.0), SR) is None
    assert tracker.assign(_clip(1.0), SR) is None
    assert tracker.speaker_count == 0


def test_reset_clears_state_but_keeps_config():
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_B}))
    _found(tracker, 1.0)
    _found(tracker, 2.0)
    assert tracker.speaker_count == 2
    tracker.reset()
    assert tracker.speaker_count == 0
    assert tracker.stats()["created"] == 0
    assert _found(tracker, 1.0) == "Speaker 1"


def test_stats_are_numbers_only():
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({1.0: VEC_A}))
    _found(tracker, 1.0)
    stats = tracker.stats()
    assert stats["created"] == 1 and stats["candidates"] == 1
    assert all(isinstance(v, int) for v in stats.values())


# ── Fix 3 (2026-09): one voice, two labels ───────────────────────────


def test_a_named_voices_short_clips_keep_the_name():
    def _profile_lookup(embedding):
        if float(np.dot(embedding, VEC_A)) > 0.9:
            return "Jane Roe", 0.95
        return None

    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_A_NEAR}),
        profile_lookup=_profile_lookup,
    )
    assert tracker.assign(_clip(1.0, duration_s=3.5), SR) == "Jane Roe"
    assert tracker.assign(_clip(2.0, duration_s=1.5), SR) == "Jane Roe"


def test_a_generic_speaker_later_recognised_is_renamed_not_duplicated():
    def _profile_lookup(embedding):
        return ("Jane Roe", 0.95) if long_clip[0] else None

    long_clip = [False]
    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_A_NEAR}),
        profile_lookup=_profile_lookup,
    )
    assert _found(tracker, 1.0) == "Speaker 1"
    long_clip[0] = True
    assert tracker.assign(_clip(2.0), SR) == "Jane Roe"
    assert tracker.speaker_count == 1
    assert tracker.drain_relabels() == [("Speaker 1", "Jane Roe")]


def test_two_labels_that_converge_on_one_voice_are_merged():
    """Two speakers founded from two noisy views of one voice. Both
    learn that voice, converge, and must become one label."""
    view_a = _unit([0.95, 0.31, 0.0])
    view_b = _unit([0.95, -0.31, 0.0])
    vectors = {1.0: _unit([0.6, 0.8, 0.0]), 2.0: _unit([0.6, -0.8, 0.0])}
    # 24 clips: a speaker founded by probation starts from two clips,
    # so its centroid takes longer to move than one founded by one.
    for k in range(24):
        vectors[3.0 + k] = view_a if k % 2 == 0 else view_b
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vectors))
    assert _found(tracker, 1.0) == "Speaker 1"
    assert _found(tracker, 2.0) == "Speaker 2"
    labels = [tracker.assign(_clip(3.0 + k), SR) for k in range(24)]
    assert tracker.speaker_count == 1
    assert ("Speaker 2", "Speaker 1") in tracker.drain_relabels()
    assert labels[-1] == "Speaker 1"


def test_two_different_voices_are_never_merged():
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({
        1.0: VEC_A, 2.0: VEC_B, 3.0: VEC_A, 4.0: VEC_B, 5.0: VEC_A_NEAR,
    }))
    for m in (1.0, 1.0, 2.0, 2.0, 3.0, 4.0, 5.0):
        tracker.assign(_clip(m), SR)
    assert tracker.speaker_count == 2
    assert tracker.drain_relabels() == []


def test_two_different_names_are_never_merged():
    names = iter([("Jane Roe", 0.95), ("John Doe", 0.95)])

    tracker = LiveSpeakerTracker(
        embed_fn=_make_embed_fn({1.0: VEC_A, 2.0: VEC_A_NEAR}),
        profile_lookup=lambda e: next(names),
    )
    assert tracker.assign(_clip(1.0), SR) == "Jane Roe"
    assert tracker.assign(_clip(2.0), SR) == "John Doe"
    assert tracker.speaker_count == 2


def test_a_merge_never_makes_the_next_label_collide():
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn({
        1.0: _unit([0.6, 0.8, 0.0]), 2.0: _unit([0.6, -0.8, 0.0]),
        3.0: _unit([0.0, 0.0, 1.0]),
        **{4.0 + k: (_unit([0.95, 0.31, 0.0]) if k % 2 == 0
                     else _unit([0.95, -0.31, 0.0])) for k in range(24)},
        40.0: _unit([0.0, -0.6, -0.8]),
    }))
    _found(tracker, 1.0)   # Speaker 1
    _found(tracker, 2.0)   # Speaker 2
    _found(tracker, 3.0)   # Speaker 3, a different person
    for k in range(24):
        tracker.assign(_clip(4.0 + k), SR)
    assert ("Speaker 2", "Speaker 1") in tracker.drain_relabels()
    assert _found(tracker, 40.0) not in {"Speaker 1", "Speaker 3"}


# ── Naming from the speaker's averaged voice (2026-10-01) ────────────

from core.live_speakers import (  # noqa: E402
    CENTROID_NAME_MIN_CLIPS, CENTROID_NAME_MIN_SECONDS,
    CENTROID_NAME_THRESHOLD,
)


def _lookup_at(sim, name="Jane Roe"):
    def lookup(embedding):
        return (name, sim) if sim >= CENTROID_NAME_THRESHOLD else None
    return lookup


def _voice_clips(n, seconds=3.0):
    vecs = {float(i): _unit([1.0, 0.05 * (i % 3), 0.0]) for i in range(n)}
    return vecs, [_clip(float(i), duration_s=seconds) for i in range(n)]


def test_a_saved_voice_is_named_once_there_is_enough_of_it():
    vecs, clips = _voice_clips(4)
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vecs),
                                 profile_lookup=_lookup_at(0.84))
    labels = [tracker.assign(c, SR) for c in clips]
    assert labels[1] == "Speaker 1"        # founded: 0.84 < 0.88 per clip
    assert labels[-1] == "Jane Roe"        # averaged voice: 0.84 >= 0.80
    assert ("Speaker 1", "Jane Roe") in tracker.drain_relabels()


def test_too_little_speech_is_not_named():
    vecs, clips = _voice_clips(2, seconds=3.0)
    assert 2 < CENTROID_NAME_MIN_CLIPS and 6.0 < CENTROID_NAME_MIN_SECONDS
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vecs),
                                 profile_lookup=_lookup_at(0.84))
    assert [tracker.assign(c, SR) for c in clips] == [None, "Speaker 1"]


def test_a_weak_match_is_never_named():
    vecs, clips = _voice_clips(6)
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vecs),
                                 profile_lookup=lambda e: ("Jane Roe", 0.74))
    assert "Jane Roe" not in [tracker.assign(c, SR) for c in clips]


def test_two_labels_recognised_as_one_saved_voice_become_one():
    a = _unit([0.6, 0.8, 0.0])
    b = _unit([0.6, -0.8, 0.0])
    vecs = {1.0: a, 2.0: b}
    for k in range(3, 11):
        vecs[float(k)] = a if k % 2 else b
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vecs),
                                 profile_lookup=_lookup_at(0.84),
                                 consolidate_threshold=0.99)
    _found(tracker, 1.0)
    _found(tracker, 2.0)
    for k in range(3, 11):
        tracker.assign(_clip(float(k)), SR)
    relabels = tracker.drain_relabels()
    assert ("Speaker 1", "Jane Roe") in relabels
    assert ("Speaker 2", "Jane Roe") in relabels
    assert tracker.speaker_count == 1


def test_many_short_clips_are_still_too_little_to_name():
    """Three clips (the clip minimum) but only ~7 s of speech: the
    seconds rule, not the clip count, holds the name back."""
    vecs = {float(i): _unit([1.0, 0.05 * i, 0.0]) for i in range(3)}
    clips = [_clip(0.0, 3.0), _clip(1.0, 3.0), _clip(2.0, 1.3)]
    assert 3.0 + 3.0 + 1.3 < CENTROID_NAME_MIN_SECONDS
    tracker = LiveSpeakerTracker(embed_fn=_make_embed_fn(vecs),
                                 profile_lookup=_lookup_at(0.84))
    assert "Jane Roe" not in [tracker.assign(c, SR) for c in clips]
