"""
The meeting invite as a limit on the LIVE speaker labels.

The live tracker used to know nothing about who was on the call: a
three-person meeting could grow to ten far-end speakers, and any saved
voice in the profile store could lend its name, including colleagues
who were not on the invite. These tests pin the three pieces that close
that gap: the head-count, the name check against the invite, and the
profile lookup's runner-up margin and filter.
"""

from __future__ import annotations

import numpy as np

from core.speaker_roster import head_count, roster_has_name, roster_names
from services.speaker_profile_service import SpeakerProfileService


# ── head_count ───────────────────────────────────────────────────────


def test_head_count_counts_people_roster_names_cannot_name():
    attendees = ["Doe, Jane [EMEA]", "John Roe <john.roe@acme.example>",
                 "jdoe@acme.example"]
    assert len(roster_names(attendees)) == 2
    assert head_count(attendees) == 3


def test_head_count_includes_the_organiser_once():
    assert head_count(["Jane Doe", "John Roe"], organizer="Jane Doe") == 2
    assert head_count(["John Roe"], organizer="Jane Doe") == 2


def test_no_attendee_list_is_unknown_not_one_person():
    """The extension calendar source carries only the organiser."""
    assert head_count([], organizer="Jane Doe") == 0
    assert head_count(None) == 0


# ── roster_has_name ──────────────────────────────────────────────────


ROSTER = roster_names(["Doe, Jane [EMEA]", "John Roe", "Ana Noh"])


def test_a_full_name_matches_in_any_order_and_without_tags():
    assert roster_has_name("Jane Doe", ROSTER)
    assert roster_has_name("John Roe", ROSTER)


def test_someone_not_on_the_invite_does_not_match():
    assert not roster_has_name("Pat Poe", ROSTER)
    assert not roster_has_name("Jane Poe", ROSTER)


def test_a_first_name_alone_matches_only_one_invitee():
    assert roster_has_name("Jane", ROSTER)
    two_janes = roster_names(["Jane Doe", "Jane Roe"])
    assert not roster_has_name("Jane", two_janes)


def test_diacritics_survive_matching():
    assert roster_has_name("Zoë Noh", roster_names(["Noh, Zoë"]))


# ── find_match margin and filter ─────────────────────────────────────


def _store(tmp_path, voices):
    svc = SpeakerProfileService(tmp_path)
    for name, vec in voices.items():
        v = np.asarray(vec, dtype=np.float32)
        svc.create(name, v / np.linalg.norm(v), session_id="S0000001")
    return svc


def _unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


def test_defaults_keep_the_post_stop_behaviour(tmp_path):
    svc = _store(tmp_path, {"Jane Doe": [1, 0, 0], "John Roe": [0.95, 0.31, 0]})
    match = svc.find_match(_unit([1, 0.05, 0]), threshold=0.75)
    assert match is not None and match[0].display_name == "Jane Doe"


def test_a_close_runner_up_withholds_the_name(tmp_path):
    """Two similar saved voices both clear the bar: neither is named."""
    svc = _store(tmp_path, {"Jane Doe": [1, 0, 0], "John Roe": [0.95, 0.31, 0]})
    probe = _unit([1, 0.12, 0])
    assert svc.find_match(probe, threshold=0.8, margin=0.08) is None


def test_a_clear_winner_is_still_named(tmp_path):
    svc = _store(tmp_path, {"Jane Doe": [1, 0, 0], "John Roe": [0, 1, 0]})
    match = svc.find_match(_unit([1, 0.05, 0]), threshold=0.8, margin=0.08)
    assert match is not None and match[0].display_name == "Jane Doe"


def test_the_filter_removes_people_not_on_the_invite(tmp_path):
    """The best-sounding saved voice is not on this call: no name, even
    though it clears the bar on its own."""
    svc = _store(tmp_path, {"Jane Doe": [1, 0, 0], "John Roe": [0, 1, 0]})
    roster = roster_names(["John Roe", "Ana Noh"])
    match = svc.find_match(
        _unit([1, 0.05, 0]), threshold=0.8, margin=0.08,
        allow=lambda p: roster_has_name(p.display_name, roster))
    assert match is None


# ── RecordingService.set_live_roster ─────────────────────────────────


class _Tracker:
    def __init__(self):
        self.cap = None

    def set_max_speakers(self, n):
        self.cap = n


class _Live:
    def __init__(self, tracker):
        self.speaker_tracker = tracker


def _service_with(tracker):
    from tests._app_import import _stub_optional_modules
    _stub_optional_modules()
    from services.recording_service import RecordingService
    svc = RecordingService.__new__(RecordingService)
    svc._live_transcriber = _Live(tracker)
    svc._live_roster = None
    return svc


def test_the_invite_caps_live_speakers_and_sets_the_name_roster():
    tracker = _Tracker()
    svc = _service_with(tracker)
    svc.set_live_roster(["Jane Doe", "John Roe", "jdoe@acme.example"],
                        organizer="Jane Doe")
    assert tracker.cap == 3
    assert svc._live_roster == ["Jane Doe", "John Roe"]


def test_an_organiser_alone_changes_nothing():
    tracker = _Tracker()
    svc = _service_with(tracker)
    svc.set_live_roster([], organizer="Jane Doe")
    assert tracker.cap is None
    assert svc._live_roster is None
