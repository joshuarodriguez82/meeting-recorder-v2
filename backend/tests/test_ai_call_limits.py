"""
How long an OpenAI-compatible model is waited for, and what is asked twice.
"""
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

# The SDK is not installed where the tests run.
sys.modules.setdefault("anthropic", MagicMock())

from core import summarizer as module  # noqa: E402
from core.summarizer import Summarizer  # noqa: E402
from utils.endpoint_guard import is_local  # noqa: E402

HOSTED = "https://api.example.com/v1"
LOCAL = "http://127.0.0.1:11434/v1"


class _Refused(Exception):
    def __init__(self, status):
        super().__init__(f"status {status}")
        self.status_code = status


def _reply(text="{}", finish="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=text), finish_reason=finish)])


@pytest.fixture
def ask(monkeypatch):
    waits, requests = [], []
    real = asyncio.wait_for

    async def wait_for(awaitable, timeout):
        waits.append(timeout)
        return await real(awaitable, 5)
    monkeypatch.setattr(module.asyncio, "wait_for", wait_for)

    def run(base_url, answers, **kwargs):
        waits.clear(), requests.clear()
        answers = list(answers)

        async def create(**request):
            requests.append(request)
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        ai = Summarizer.__new__(Summarizer)
        ai._provider, ai._model = "openai", "some-model"
        ai._local = is_local(base_url)
        ai._openai_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        return asyncio.run(ai._chat("Hello", **kwargs))
    return SimpleNamespace(run=run, waits=waits, requests=requests)


@pytest.mark.parametrize("base_url,live,expected", [
    (HOSTED, True, 20), (HOSTED, False, 300),
    (LOCAL, True, 120), (LOCAL, False, 600)])
def test_the_wait(ask, base_url, live, expected):
    ask.run(base_url, [_reply()], timeout=20, live=live)
    assert ask.waits == [expected]


@pytest.mark.parametrize("url,local", [
    (LOCAL, True), ("http://192.168.1.5:1234/v1", True),
    ("https://gpu-box:8443", True), ("https://gpu.local/v1", True),
    (HOSTED, False), ("https://localhost.example.com", False),
    ("https://[2606:4700::1111]/v1", False), ("", False)])
def test_what_is_local(url, local):
    assert is_local(url) is local


def test_a_server_without_json_mode_is_asked_plainly(ask):
    assert ask.run(HOSTED, [_Refused(400), _reply("{1}")],
                   json_mode=True) == "{1}"
    assert ["response_format" in r for r in ask.requests] == [True, False]


@pytest.mark.parametrize("failure", [
    TimeoutError(), _Refused(429), _Refused(401), _Refused(500)])
def test_any_other_failure_is_not_doubled(ask, failure):
    with pytest.raises(type(failure)):
        ask.run(HOSTED, [failure, _reply()], json_mode=True)
    assert len(ask.requests) == 1


@pytest.mark.parametrize("json_mode", [True, False])
def test_a_reply_without_an_answer_says_what_the_server_said(ask, json_mode):
    empty = SimpleNamespace(choices=[], error={"message": "Upstream is down"})
    with pytest.raises(RuntimeError, match="Upstream is down"):
        ask.run(HOSTED, [empty], json_mode=json_mode)


def test_cut_off_json_has_no_sentence_after_it(ask):
    cut = _reply('{"risks": []}', finish="length")
    assert ask.run(HOSTED, [cut], json_mode=True) == '{"risks": []}'
    assert "cut off" in ask.run(HOSTED, [cut])


def _error_reply(code, message):
    return SimpleNamespace(choices=[], error={"code": code, "message": message})


def test_a_refusal_inside_a_200_is_asked_again_plainly(ask):
    """OpenRouter answers 200 and puts the provider's error in the body."""
    refused = _error_reply(400, "response_format is not supported")
    assert ask.run(HOSTED, [refused, _reply('{"a": 1}')],
                   json_mode=True) == '{"a": 1}'
    assert "response_format" not in ask.requests[1]


def test_a_rate_limit_inside_a_200_can_be_told(ask):
    with pytest.raises(RuntimeError, match="429"):
        ask.run(HOSTED, [_error_reply(429, "Provider returned error")],
                json_mode=True)
    assert len(ask.requests) == 1


def test_a_local_servers_500_is_asked_again_plainly(ask):
    assert ask.run(LOCAL, [_Refused(500), _reply("{}")], json_mode=True) == "{}"
    assert "response_format" not in ask.requests[1]
