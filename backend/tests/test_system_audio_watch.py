"""When does the system-audio stream need reopening?

Field data 2026-12-18 (macOS, ScreenCaptureKit): system audio arrived
for the first 496 s of a 1890 s recording and then stopped. Nothing was
logged, the stream was never reopened, and the microphone carried on
alone for the remaining 23 minutes. core/system_audio_watch.py is the
decision that was missing; these tests pin it without a Mac.
"""

from core.system_audio_watch import StreamWatch, reason_token


def _watch(started_at=0.0, **kw):
    kw.setdefault("stall_after_s", 10.0)
    kw.setdefault("retry_delays_s", (0.0, 5.0, 15.0, 60.0))
    return StreamWatch(started_at=started_at, **kw)


def test_nothing_is_due_while_audio_arrives():
    w = _watch()
    for t in range(0, 600):
        w.block(float(t))
        assert w.due(t + 0.5) is None
    assert w.restarts == 0
    assert w.lost_s(600.0) == 0.0


def test_a_stream_that_goes_quiet_is_due_after_the_stall_window():
    w = _watch(started_at=100.0)
    w.block(100.0)
    assert w.due(109.9) is None
    reason = w.due(110.0)
    assert reason and "10" in reason


def test_a_stream_that_never_delivers_is_due_too():
    w = _watch()
    assert w.due(9.0) is None
    assert w.due(10.0)


def test_a_stop_reported_by_the_system_is_due_at_once():
    w = _watch(started_at=100.0)
    w.block(100.0)
    w.stopped("SCStreamErrorDomain -3821")
    assert w.due(100.1) == "SCStreamErrorDomain -3821"


def test_a_reopened_stream_gets_the_stall_window_before_it_is_judged():
    w = _watch(started_at=100.0)
    w.block(100.0)
    assert w.due(110.0)
    w.reopened(110.0, ok=True)
    assert w.restarts == 1
    assert w.due(119.9) is None       # still inside its first window
    assert w.due(120.0)               # reopened, and still nothing


def test_a_stop_notice_is_cleared_by_a_successful_reopen():
    w = _watch(started_at=100.0)
    w.block(100.0)
    w.stopped("stopped by the system")
    assert w.due(100.1)
    w.reopened(100.1, ok=True)
    w.block(100.5)
    assert w.due(105.0) is None


def test_a_failed_reopen_is_retried_with_growing_delays_up_to_a_cap():
    w = _watch(started_at=100.0)
    w.block(100.0)
    assert w.due(110.0)
    w.reopened(110.0, ok=False)
    assert w.failures == 1
    assert w.due(114.9) is None and w.due(115.0)       # 5 s
    w.reopened(115.0, ok=False)
    assert w.due(129.9) is None and w.due(130.0)       # 15 s
    w.reopened(130.0, ok=False)
    assert w.due(189.9) is None and w.due(190.0)       # 60 s
    w.reopened(190.0, ok=False)
    assert w.due(249.9) is None and w.due(250.0)       # capped at 60 s
    assert w.restarts == 0 and w.failures == 4


def test_audio_coming_back_resets_the_delays_and_counts_what_was_lost():
    w = _watch(started_at=100.0)
    w.block(100.0)
    assert w.due(110.0)
    w.reopened(110.0, ok=False)
    w.reopened(115.0, ok=True)
    w.block(118.0)                    # 18 s without system audio
    assert w.lost_s(118.0) == 18.0
    assert w.due(127.9) is None
    # The next stall starts again from the short delays.
    assert w.due(128.0)
    w.reopened(128.0, ok=False)
    assert w.due(133.0)


def test_an_ordinary_gap_between_blocks_is_not_counted_as_lost():
    w = _watch(started_at=100.0)
    w.block(100.0)
    w.block(104.0)
    assert w.lost_s(104.0) == 0.0


def test_a_stall_still_open_at_the_end_is_counted():
    """The 2026-12-18 recording: audio until 496 s, stopped at 1890 s."""
    w = _watch()
    for t in range(0, 497):
        w.block(float(t))
    assert w.lost_s(1890.0) == 1394.0


def test_a_stream_that_delivers_before_its_open_returns_is_not_held_back():
    """ScreenCaptureKit can deliver before the start call completes. An
    attempt counted after that block would hold the next reopen back
    for a full window if the new stream died at once."""
    w = _watch(started_at=100.0)
    w.block(100.0)
    assert w.due(110.0)
    w.opening(110.0)
    w.block(110.2)                    # the new stream, already flowing
    w.reopened(110.3, ok=True)
    assert w.restarts == 1
    w.stopped("stopped again")
    assert w.due(110.4) == "stopped again"


def test_a_block_from_before_the_reopen_does_not_count_as_the_new_stream():
    w = _watch(started_at=100.0)
    w.block(100.0)
    assert w.due(110.0)
    w.opening(110.0)
    w.reopened(110.3, ok=True)
    assert w.due(119.0) is None       # still inside its first window


def test_a_stop_during_the_reopen_is_not_forgotten():
    """macOS can end the replacement while its start is still being
    confirmed. Clearing that notice left the stream dead until the
    stall window ran out."""
    w = _watch(started_at=100.0)
    w.block(100.0)
    w.stopped("display changed")
    assert w.due(101.0) == "display changed"
    w.opening(101.0)
    w.stopped("display changed again")
    w.reopened(101.5, ok=True)
    assert w.due(101.6) is None               # not a tight loop
    assert w.due(106.5) == "display changed again"


def test_a_reopen_that_fails_still_knows_why_it_was_needed():
    w = _watch(started_at=100.0)
    w.block(100.0)
    w.stopped("display changed")
    w.opening(101.0)
    w.reopened(101.5, ok=False)
    assert w.due(106.5) == "display changed"


def test_a_short_outage_macos_reported_counts_as_lost():
    """Below the stall window, but not a guess: macOS said it stopped.
    Several of these add up to a stretch worth telling the user about."""
    w = _watch(started_at=100.0)
    for start in (100.0, 200.0, 300.0):
        w.block(start)
        w.stopped("display changed")
        w.opening(start + 0.5)
        w.block(start + 4.0)
        w.reopened(start + 4.1, ok=True)
        for t in range(5, 100):
            w.block(start + t)
    assert w.lost_s(399.0) == 12.0


# The event log keeps space-free tokens only and stores anything else
# as "<redacted:not-a-token>" (utils/events.py).

def test_the_stop_reason_survives_the_event_log():
    from utils import events
    kept = reason_token(
        "com.apple.ScreenCaptureKit.SCStreamErrorDomain -3821: "
        "The stream was stopped by the system")
    assert kept == "com.apple.ScreenCaptureKit.SCStreamErrorDomain_-3821"
    assert events._scrub_value(kept) == kept


def test_a_reason_without_a_code_is_still_a_token():
    from utils import events
    for text in ("stopped by the system", "", None,
                 "a very long sentence " * 10):
        kept = reason_token(text)
        assert kept and events._scrub_value(kept) == kept
