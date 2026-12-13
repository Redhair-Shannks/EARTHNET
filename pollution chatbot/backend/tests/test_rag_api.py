"""HTTP layer: the internal token, scopes built server-side, ingest path guard, and /assistant/ask routing."""

import pytest
from fastapi.testclient import TestClient

from app.rag import config
from app.rag.ingest import ingest_document

from conftest import make_pdf

TOKEN = "test-internal-token"
HEADERS = {"X-Internal-Token": TOKEN}
CONSENT = ("The PM10 emission limit for the kiln stack of Raipur Cement Works is 50 mg/Nm3. "
           "Any change to the discharge point needs written approval from the regional officer.")


@pytest.fixture
def client(monkeypatch, chunk_store, upload_root):
    monkeypatch.setattr(config, "INTERNAL_TOKEN", TOKEN)
    monkeypatch.setattr(config, "QUERY_LOG_PATH", upload_root.parent / "logs" / "q.jsonl")
    from app.main import app

    return TestClient(app)


@pytest.fixture
def indexed(chunk_store, upload_root):
    pdf = make_pdf(upload_root / "consent.pdf", [[("h", "Consent to Operate"), ("p", CONSENT)]])
    ingest_document("docA", str(pdf), "indA", "reg1", "consent.pdf", on_status=lambda *_: None)
    return pdf


def _ask(client, question, scope, **extra):
    return client.post("/assistant/ask", headers=HEADERS, json={"question": question, "scope": scope, **extra})


def test_requires_internal_token(client):
    body = {"question": "x", "scope": {"role": "super_admin"}}
    assert client.post("/assistant/ask", json=body).status_code == 401
    assert client.post("/assistant/ask", json=body, headers={"X-Internal-Token": "wrong"}).status_code == 401


def test_disabled_without_configured_token(client, monkeypatch):
    monkeypatch.setattr(config, "INTERNAL_TOKEN", "")
    r = client.post("/assistant/ask", json={"question": "x", "scope": {"role": "super_admin"}}, headers=HEADERS)
    assert r.status_code == 503


def test_scoped_roles_fail_closed(client):
    assert _ask(client, "x", {"role": "industry"}).status_code == 403
    assert _ask(client, "x", {"role": "regional_officer"}).status_code == 403
    assert _ask(client, "x", {"role": "citizen"}).status_code == 422


def test_ingest_rejects_paths_outside_upload_root(client, tmp_path):
    outside = tmp_path / "elsewhere.pdf"
    outside.write_bytes(b"%PDF-1.4")
    r = client.post("/rag/ingest", headers=HEADERS, json={
        "doc_id": "d", "file_path": str(outside), "industry_id": "indA", "filename": "x.pdf"})
    assert r.status_code == 400 and "RAG_UPLOAD_ROOT" in r.json()["detail"]


def test_ingest_endpoint_indexes_in_background(client, upload_root, chunk_store):
    pdf = make_pdf(upload_root / "late.pdf", [[("p", CONSENT)]])
    r = client.post("/rag/ingest", headers=HEADERS, json={
        "doc_id": "docL", "file_path": str(pdf), "industry_id": "indL", "region_id": "reg9", "filename": "late.pdf"})
    assert r.status_code == 202 and r.json()["status"] == "processing"
    # TestClient runs background tasks before returning.
    assert chunk_store.count("docL") >= 1
    assert client.delete("/rag/documents/docL", headers=HEADERS).json()["deleted"]
    assert chunk_store.count("docL") == 0


def test_document_answer_cites_sources(client, indexed, fake_models):
    r = _ask(client, "Who must approve a change in the discharge point?", {"role": "industry", "industry_id": "indA"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["route"] == "documents" and not data["not_found"]
    assert "[S1]" in data["answer"] and data["cited"] == ["S1"]
    assert data["sources"][0]["filename"] == "consent.pdf" and data["sources"][0]["page"] == 1
    assert config.QUERY_LOG_PATH.exists()


def test_not_found_reply(client, indexed):
    data = _ask(client, "Who won the football world cup?", {"role": "industry", "industry_id": "indA"}).json()
    assert data["not_found"] and data["answer"] == config.NOT_FOUND_MESSAGE and data["sources"] == []


def test_other_industry_gets_nothing(client, indexed):
    data = _ask(client, "PM10 emission limit kiln stack", {"role": "industry", "industry_id": "indB"}).json()
    assert data["not_found"] and data["sources"] == []


def test_number_question_goes_to_database_for_officers(client, indexed, fake_models, monkeypatch):
    _, generator = fake_models
    generator.route = "database"
    calls = {}
    monkeypatch.setattr("app.rag.assistant._database_context", lambda q: calls.setdefault("db", {
        "queries": [{"collection": "monitoringreports"}], "industry_mapping": {}, "summary": {"monitoringreports": 3},
        "data_context": "[]", "raw_data": {}}))
    monkeypatch.setattr("app.services.llm_service.generate_reasoning", lambda q, ctx, m=None: "Average SO2 was 41.")
    data = _ask(client, "What was the average SO2 last month?",
                {"role": "regional_officer", "region_id": "reg1"}, allow_database=True).json()
    assert data["route"] == "database" and data["answer"] == "Average SO2 was 41." and "db" in calls


def test_industry_users_never_reach_the_database(client, indexed, fake_models, monkeypatch):
    _, generator = fake_models
    generator.route = "database"
    monkeypatch.setattr("app.rag.assistant._database_context", lambda q: pytest.fail("database path used"))
    data = _ask(client, "What was the average SO2 last month?", {"role": "industry", "industry_id": "indA"}).json()
    assert data["route"] == "documents" and data["notes"]


def test_health(client, indexed):
    data = client.get("/rag/health", headers=HEADERS).json()
    assert data["chunks"] >= 1 and data["chunks"] == data["bm25_chunks"]
