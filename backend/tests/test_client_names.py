"""A client is found however its name is written.

Its settings are kept under the name in lower case, its meetings and
documents under the name as typed. An assistant that asked for the first
was told that no document of any client was indexed.
"""
import asyncio
import json
from pathlib import Path

import numpy as np
import pytest

from core.embeddings import MODEL_ID
from test_boot_smoke import isolated_server  # noqa: F401
from utils.client_names import same_client
from utils.embedding_store import save_payload


def test_what_counts_as_the_same_name():
    assert same_client(" ACME  Corp", "acme corp")
    assert same_client(None, "")
    assert not same_client("Acme Corp", "Acme/Corp")


@pytest.fixture
def svc(isolated_server, monkeypatch):  # noqa: F811
    server = isolated_server
    monkeypatch.setattr(server, "svc", server.Services())
    svc = server.svc
    svc.load_settings()
    folder = Path(svc.session_svc.recordings_dir)
    (folder / "session_S1.json").write_text(json.dumps({
        "session_id": "S1", "display_name": "Kickoff", "client": "Acme",
        "project": "", "started_at": "2026-03-02T09:00:00"}))
    (folder / "session_S1.commitments.json").write_text(json.dumps([{
        "id": "C1", "session_id": "S1", "owner": "Jane Doe",
        "description": "Send the plan", "quote": "I will send the plan",
        "timestamp_seconds": 5, "due_date_iso": "", "side": "customer",
        "status": "awaiting"}]))
    docs = folder / "doc_index"
    docs.mkdir(exist_ok=True)
    save_payload(docs / "doc_1.npz", docs / "doc_1.json",
                 embeddings=np.ones((1, 8), dtype=np.float32) / np.sqrt(8),
                 meta={
                     "model_id": MODEL_ID, "client": "Acme",
                     "doc_name": "sow.docx", "doc_path": "/x/sow.docx",
                     "chunks": [{"text": "Scope of work"}]})
    monkeypatch.setattr("core.embeddings.is_available", lambda: True)
    monkeypatch.setattr("core.embeddings.embed_query", lambda q: np.ones(8, dtype=np.float32) / np.sqrt(8))
    return svc


@pytest.mark.parametrize("name", ["Acme", "acme", "ACME"])
def test_documents_commitments_and_search(svc, name):
    from routers.clients import get_client_knowledge_status
    status = asyncio.run(get_client_knowledge_status(name))
    assert status["indexed_documents"] == 1
    assert [r["doc_name"] for r in svc.search_svc.search(
        "scope", client=name) if r["source"] == "document"] == ["sow.docx"]
    assert len(svc.commitments_svc.list_all(client=name)) == 1
    assert svc.commitments_svc.list_all(client="Globex") == []
