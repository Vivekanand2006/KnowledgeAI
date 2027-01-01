
import time

import pytest
from fastapi.testclient import TestClient

import main
import report
from llm import LLMError
from tests.conftest import HANDBOOK


@pytest.fixture
def client(kb, tmp_path, monkeypatch):
    monkeypatch.setattr(report, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(main, "RATE_LIMIT_PER_MIN", 0)
    monkeypatch.delenv("APP_ACCESS_KEY", raising=False)
    monkeypatch.delenv("ENABLE_ACCOUNTS", raising=False)
    monkeypatch.setattr(main, "_accounts", None)
    with TestClient(main.app) as test_client:
        yield test_client


def upload(client, name="handbook.txt", data=HANDBOOK.encode(), ctype="text/plain"):
    return client.post("/upload", files={"file": (name, data, ctype)})


# ── upload validation ────────────────────────────────────────────────────────
def test_upload_ok(client):
    response = upload(client)
    assert response.status_code == 200 and response.json()["status"] == "ready"


@pytest.mark.parametrize("name,data,status", [
    ("tool.exe", b"x", 415),
    ("empty.txt", b"", 400),
    ("broken.pdf", b"%PDF-1.4 garbage", 422),
])
def test_upload_rejections_use_real_status_codes(client, name, data, status):
    response = upload(client, name, data)
    assert response.status_code == status and "detail" in response.json()


def test_upload_too_large(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 100)
    assert upload(client, data=b"x" * 500).status_code == 413


def test_upload_filename_is_sanitised(client):
    assert upload(client, "../../etc/evil.txt").json()["filename"] == "evil.txt"


# ── asking ───────────────────────────────────────────────────────────────────
def test_ask_without_documents_is_400(client):
    response = client.post("/ask", json={"question": "hi", "chat_history": []})
    assert response.status_code == 400


def test_ask_validation(client):
    assert client.post("/ask", json={"question": "   "}).status_code == 422
    assert client.post("/ask", json={"question": "ok", "chat_history": [{"role": "hacker", "content": "x"}]}).status_code == 422


def test_ask_and_stream(client, fake_llm):
    upload(client)
    body = {"question": "What is the notice period for resigning?", "chat_history": []}
    answer = client.post("/ask", json=body).json()
    assert "30 days" in answer["answer"] and answer["citations"]
    with client.stream("POST", "/ask/stream", json=body) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        text = "".join(response.iter_text())
    assert "data: [DONE]" in text and '"type": "citations"' in text


def test_ask_scoped_to_missing_document_is_404(client):
    upload(client)
    assert client.post("/ask", json={"question": "notice?", "doc_name": "nope.txt"}).status_code == 404


def test_llm_outage_is_a_clean_502(client, fake_llm):
    upload(client)
    fake_llm.fail_stream = LLMError("The AI service is busy.", 502)
    # streaming reports it as an event instead (status is already 200 once streaming starts)
    with client.stream("POST", "/ask/stream", json={"question": "What is the notice period for resigning?"}) as r:
        assert '"type": "error"' in "".join(r.iter_text())


# ── compare and reports ──────────────────────────────────────────────────────
def test_compare_flow_and_counters(client, fake_llm):
    upload(client, "a.txt")
    upload(client, "b.txt", b"Another handbook with different content about parking permits.")
    assert client.post("/compare", json={"doc1_name": "a.txt", "doc2_name": "a.txt"}).status_code == 400
    assert client.post("/compare", json={"doc1_name": "a.txt", "doc2_name": "zzz.txt"}).status_code == 404
    fake_llm.fail_chat = LLMError("down", 502)
    assert client.post("/compare", json={"doc1_name": "a.txt", "doc2_name": "b.txt"}).status_code == 502
    assert client.get("/stats").json()["comparisons_done"] == 0          # failures are not counted
    fake_llm.fail_chat = None
    assert client.post("/compare", json={"doc1_name": "a.txt", "doc2_name": "b.txt"}).status_code == 200
    assert client.get("/stats").json()["comparisons_done"] == 1


def test_report_pdf_and_download(client, fake_llm, monkeypatch):
    upload(client)
    monkeypatch.setattr("llm.chat", lambda *a, **k: "## Summary\n**Key** points & <tags> costs ₹500\n- first item\n1. numbered\nPLAIN HEADING:\nText")
    assert client.post("/report", json={"report_type": "nonsense"}).status_code == 400
    result = client.post("/report", json={"doc_name": "handbook.txt", "report_type": "summary"})
    assert result.status_code == 200 and result.json()["pdf_filename"]
    download = client.get(f"/report/download/{result.json()['pdf_filename']}")
    assert download.status_code == 200 and download.headers["content-type"] == "application/pdf"
    assert download.content.startswith(b"%PDF")


@pytest.mark.parametrize("name", ["missing.pdf", "report_20240101_000000.pdf", "..%2Fmain.py", "report_x.pdf"])
def test_download_unknown_or_unsafe_names_are_404(client, name):
    assert client.get(f"/report/download/{name}").status_code == 404


# ── documents, stats, health ─────────────────────────────────────────────────
def test_documents_stats_delete_and_health(client):
    upload(client, "a.txt")
    upload(client, "b.txt", b"Parking permits are issued by the front desk every Monday morning.")
    assert [d["name"] for d in client.get("/documents").json()["documents"]] == ["a.txt", "b.txt"]
    stats = client.get("/stats").json()
    assert stats["total_documents"] == 2 and stats["indexed_chunks"] >= 2
    assert client.delete("/documents/a.txt").status_code == 200
    assert client.delete("/documents/a.txt").status_code == 404
    assert client.get("/health").json()["documents"] == 1
    assert client.delete("/documents").status_code == 200
    assert client.get("/stats").json()["total_documents"] == 0


# ── security ─────────────────────────────────────────────────────────────────
def test_access_key_gate(client, monkeypatch):
    monkeypatch.setenv("APP_ACCESS_KEY", "s3cret")
    assert client.get("/health").json()["access_key_required"] is True      # health stays open
    assert client.get("/stats").status_code == 401
    assert client.delete("/documents").status_code == 401
    assert client.get("/stats", headers={"X-Access-Key": "wrong"}).status_code == 401
    assert client.get("/stats", headers={"X-Access-Key": "s3cret"}).status_code == 200
    assert client.get("/stats?key=s3cret").status_code == 401               # a key in the URL is never accepted


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(main, "RATE_LIMIT_PER_MIN", 3)
    main._hits.clear()
    codes = [client.post("/ask", json={"question": "hello there"}).status_code for _ in range(5)]
    assert codes[:3] == [400, 400, 400] and codes[3:] == [429, 429]
    assert client.post("/ask", json={"question": "x"}).headers.get("retry-after")


def test_cors_only_allows_configured_origins(client):
    allowed = client.get("/health", headers={"Origin": "http://localhost:5173"})
    denied = client.get("/health", headers={"Origin": "https://evil.example"})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in denied.headers


def test_origin_parsing_removes_trailing_slashes():
    assert main._parse_origins("https://app.vercel.app/, http://localhost:5173") == ["https://app.vercel.app", "http://localhost:5173"]
    assert main._parse_origins("*") == ["*"]


def test_rate_limiter_forgets_quiet_clients(monkeypatch):
    main._hits.clear()
    monkeypatch.setattr(main, "RATE_LIMIT_PER_MIN", 5)
    for i in range(1200):                      # 1,200 different clients, each seen once, long ago
        main._hits[f"10.0.{i // 250}.{i % 250}"].append(time.monotonic() - 1000)

    class Fake:
        client = type("C", (), {"host": "203.0.113.9"})()

    main.rate_limit(Fake())
    assert len(main._hits) < 50
    main._hits.clear()
