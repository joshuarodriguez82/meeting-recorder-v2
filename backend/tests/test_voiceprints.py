"""Saved voices: how a confirmed match changes one, and what may be one."""
import json

import numpy as np
import pytest

from services.speaker_profile_service import SpeakerProfileService


def _unit(*v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


A, B = _unit(1, 0, 0), _unit(0, 1, 0)


@pytest.fixture
def store(tmp_path):
    return SpeakerProfileService(tmp_path)


def _voice(profile):
    return np.asarray(profile.embedding, dtype=np.float32)


def test_the_first_confirmation_keeps_the_voice_it_was_made_from(store):
    """It replaced it: one wrong click and the profile was someone else."""
    made = store.create("Jane Doe", A, "S1")
    once = _voice(store.confirm_match(made.profile_id, B, "S2"))
    assert once @ A == pytest.approx(once @ B, abs=1e-5)
    twice = _voice(store.confirm_match(made.profile_id, A, "S3"))
    assert twice @ A > twice @ B
    assert np.linalg.norm(twice) == pytest.approx(1, abs=1e-5)
    assert store.get(made.profile_id).confirmation_count == 2


@pytest.mark.parametrize("bad", [
    np.array([np.nan, 0, 0]), np.array([np.inf, 0, 0]), np.zeros(3)])
def test_what_is_no_voice_is_not_saved(store, bad):
    with pytest.raises(ValueError):
        store.create("Jane Doe", bad, "S1")
    made = store.create("Jane Doe", 5 * A, "S1")
    assert _voice(made) == pytest.approx(A)
    store.confirm_match(made.profile_id, bad, "S2")
    assert _voice(store.get(made.profile_id)) == pytest.approx(A)
    json.loads(store.path.read_text(), parse_constant=pytest.fail)


def test_a_damaged_profile_is_mended_by_the_next_confirmation(store):
    made = store.create("Jane Doe", A, "S1")
    made.embedding = [float("nan")] * 3
    store.confirm_match(made.profile_id, B, "S2")
    assert _voice(store.get(made.profile_id)) == pytest.approx(B)


def test_merging_with_a_damaged_or_odd_one(store):
    good = store.create("Jane Doe", A, "S1")
    nan, long = (store.create("J. Doe", A, s) for s in ("S2", "S3"))
    nan.embedding, long.embedding = [float("nan")] * 3, [1.0, 0, 0, 0]
    good.confirmation_count = 1
    merged = store.merge(
        [good.profile_id, nan.profile_id, long.profile_id], "Jane Doe")
    assert _voice(merged) == pytest.approx(A)
    assert merged.sessions_seen_in == ["S1", "S2", "S3"]
    assert len(store.list_all()) == 1


def test_nothing_usable_to_merge_keeps_the_profiles(store):
    two = [store.create("Jane Doe", A, "S1"), store.create("J", A, "S2")]
    for p in two:
        p.embedding = [float("nan")] * 3
    assert store.merge([p.profile_id for p in two], "Jane Doe") is None
    assert len(store.list_all()) == 2


def test_an_uninvited_known_voice_is_not_called_by_an_invited_name(store):
    store.create("Jane Doe", _unit(0.8, 0.6, 0), "S1")
    store.create("John Roe", A, "S2")

    def invited(p):
        return p.display_name == "Jane Doe"
    assert store.find_match(A, 0.75)[0].display_name == "John Roe"
    assert store.find_match(A, 0.75, allow=invited) is None
    near = store.find_match(_unit(0.85, 0.5, 0), 0.75, allow=invited)
    assert near[0].display_name == "Jane Doe"
