"""
Where the words of a running call are sent, and when an AI client goes.
The real app, with its data in a temporary folder.
"""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from test_boot_smoke import isolated_server  # noqa: F401


def _ask(server):
    from routers.qa import QAInlineRequest, qa_inline_stream

    async def run():
        reply = await qa_inline_stream(
            QAInlineRequest(query="What was that?", context="Them: forty-two"))
        return "".join([str(part) async for part in reply.body_iterator])
    return asyncio.run(run())


@pytest.fixture
def app(isolated_server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(isolated_server, "svc", isolated_server.Services())
    monkeypatch.setattr(
        isolated_server, "_ensure_auto_record_service", lambda: None)
    isolated_server.svc.load_settings()
    return isolated_server


def test_a_question_about_the_call_goes_to_the_live_model(app, monkeypatch):
    used = []

    async def answer(self, query, context, summarizer):
        used.append(summarizer)
        yield "42"
    monkeypatch.setattr(type(app.svc.qa_svc), "stream_inline_answer", answer)
    app.svc.summarizer, app.svc.live_summarizer = "main", "on my own network"
    assert "42" in _ask(app)
    assert used == ["on my own network"]


def test_it_is_not_sent_to_the_main_one_instead(app):
    app.svc.summarizer, app.svc.live_summarizer = "main", None
    app.svc.live_ai_problem = "The live address is refused."
    with pytest.raises(HTTPException, match="live address is refused"):
        _ask(app)


def _save(server, **changes):
    fields = asyncio.run(server.get_settings())
    fields = fields if isinstance(fields, dict) else fields.model_dump()
    return asyncio.run(server.save_settings(
        server.SettingsDTO(**{**fields, **changes})))


def test_a_removed_key_is_not_used_any_more(app, monkeypatch):
    monkeypatch.setattr(app, "Summarizer", lambda **k: SimpleNamespace(**k))
    _save(app, anthropic_api_key="k-EXAMPLE")
    assert app.svc.summarizer.api_key == "k-EXAMPLE"
    _save(app, anthropic_api_key="")
    assert app.svc.summarizer is None and app.svc.live_summarizer is None


def test_a_recordings_folder_it_cannot_write_to_is_refused(
        app, tmp_path, monkeypatch):
    """An existing one passed, and then the app failed at every start."""
    import tempfile
    from routers import settings
    before = app.svc.settings.recordings_dir
    real = tempfile.TemporaryFile

    def read_only(*args, dir=None, **kwargs):
        if str(dir).endswith("locked"):
            raise PermissionError(13, "Permission denied")
        return real(*args, dir=dir, **kwargs)
    monkeypatch.setattr(settings.tempfile, "TemporaryFile", read_only)
    (tmp_path / "locked").mkdir()
    with pytest.raises(HTTPException) as refused:
        _save(app, recordings_dir=str(tmp_path / "locked"))
    assert refused.value.status_code == 400
    assert "Nothing was saved" in refused.value.detail
    assert app.Settings.from_env().recordings_dir == before
