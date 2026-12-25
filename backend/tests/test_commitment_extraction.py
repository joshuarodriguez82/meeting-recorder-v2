"""Finding commitments in a transcript: the request, and what a failure does."""
import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from services import commitments_service as cs
from test_boot_smoke import isolated_server  # noqa: F401

ONE = {"owner": "Jane Doe", "description": "Send the plan tomorrow",
       "quote": "I will send the plan tomorrow", "timestamp_seconds": 5,
       "due_date_iso": "", "side": "customer"}


class _AI:
    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def _budget(self, n):
        return n

    async def _chat(self, prompt, **_):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _session(text="[00:05] Jane Doe: I will send the plan tomorrow\n"):
    return SimpleNamespace(
        session_id="S1", segments=[1], full_transcript=lambda: text,
        started_at=datetime(2026, 3, 2, 9, 0), client="Acme", notes="",
        capture_warning=None)


def _find(ai, session=None, **kw):
    return asyncio.run(cs.extract_commitments_from_session(
        ai, session or _session(), **kw))


def test_tomorrow_is_the_day_after_the_meeting():
    ai = _AI(json.dumps([ONE]))
    [found] = _find(ai, notes="Only one side was recorded.")
    assert found.due_date_iso == "2026-03-03"
    assert "2026-03-02" in ai.prompts[0]
    assert "Only one side was recorded." in ai.prompts[0]


def test_the_end_of_a_long_meeting_is_read_too():
    text = "".join(f"[{i}] Jane Doe: line {i} {'x' * 90}\n"
                   for i in range(2000)) + "[2000] Jane Doe: the last line"
    ai = _AI(*[json.dumps([ONE])] * 3)
    assert len(_find(ai, _session(text))) == 3
    assert "the last line" in ai.prompts[-1]
    assert "".join(cs._transcript_parts(text)) == text
    assert max(map(len, cs._transcript_parts(text))) <= cs._MAX_PART_CHARS


@pytest.mark.parametrize("answer", [
    TimeoutError("too slow"), "Sorry, I cannot do that.", '[{"owner": "Ja'])
def test_a_failure_is_not_an_empty_list(answer):
    with pytest.raises(Exception):  # noqa: B017 - any of them
        _find(_AI(answer))
    assert _find(_AI("[]")) == []


def test_a_failed_run_keeps_the_commitments_there_are(
        isolated_server, monkeypatch):  # noqa: F811
    """They were replaced with nothing, and the answer was "0 found"."""
    from routers import commitments as routes
    server = isolated_server
    monkeypatch.setattr(server, "svc", server.Services())
    server.svc.load_settings()
    server.svc.summarizer = _AI("nonsense")
    monkeypatch.setattr(server.svc.session_svc, "load_full",
                        lambda sid: _session())
    replaced = []
    monkeypatch.setattr(server.svc.commitments_svc,
                        "replace_session_commitments",
                        lambda *a: replaced.append(a))
    [handler] = [getattr(routes, n) for n in dir(routes)
                 if "extract" in n and n != "extract_commitments_from_session"]
    with pytest.raises(HTTPException) as e:
        asyncio.run(handler("S1"))
    assert e.value.status_code == 502 and replaced == []


def test_a_part_without_commitments_does_not_cost_the_others(monkeypatch):
    monkeypatch.setattr(cs, "_MAX_PART_CHARS", 60)
    two = _session("[00:05] Jane Doe: I will send the plan tomorrow\n" * 2)
    none = "There are no commitments in this part."
    for answers in ([json.dumps([ONE]), none], [none, json.dumps([ONE])]):
        assert len(_find(_AI(*answers), two)) == 1
    # A list that broke off is something else: part of it is missing.
    for answers in ([none, none], [json.dumps([ONE]), '[{"owner": "Ja']):
        with pytest.raises(ValueError):
            _find(_AI(*answers), two)
