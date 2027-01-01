import io
import json
import logging
import shutil
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

import extractors
import main
import report
import store
from citation_resolver import resolve_citations
from errors import UnprocessableError, UnsupportedMediaError
from rag import KnowledgeBase
from tests.conftest import HANDBOOK, FakeEmbedder


# ── helpers: build real files ────────────────────────────────────────────────
def scanned_pdf(text="Notice period is thirty days"):
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 300), "white")
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 40)
    except OSError:
        font = ImageFont.load_default()
    ImageDraw.Draw(image).text((30, 100), text, fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=250)
    page.insert_image(page.rect, stream=buffer.getvalue())
    return doc.tobytes()


def text_pdf(pages=1):
    import pymupdf

    doc = pymupdf.open()
    for number in range(pages):
        doc.new_page().insert_text((72, 72), f"Hello from page {number + 1}")
    return doc.tobytes()


def docx_bytes():
    from docx import Document

    doc = Document()
    doc.add_paragraph("Intro paragraph about leave.")
    table = doc.add_table(rows=2, cols=2)
    for r, row in enumerate([("Item", "Days"), ("Annual leave", "24")]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    doc.add_paragraph("Closing paragraph.")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def pptx_bytes():
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Quarterly plan"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(5), Inches(1)).table
    for r, row in enumerate([("Region", "Target"), ("North", "500")]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    slide.notes_slide.notes_text_frame.text = "Remember to mention the budget."
    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def xlsx_bytes():
    import openpyxl

    book = openpyxl.Workbook()
    book.active.title = "Budget"
    book.active.append(["Item", "Cost"])
    book.active.append(["Laptop", 1200])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


# ── real files are read correctly ────────────────────────────────────────────
def test_office_files_are_read_including_tables_and_notes():
    pages, _ = extractors.extract_pages(docx_bytes(), "a.docx")
    assert "Annual leave | 24" in pages[0]["text"] and pages[0]["text"].index("Intro") < pages[0]["text"].index("Closing")
    pages, total = extractors.extract_pages(pptx_bytes(), "a.pptx")
    assert "North | 500" in pages[0]["text"] and "Speaker notes: Remember to mention the budget." in pages[0]["text"] and total == 1
    pages, _ = extractors.extract_pages(xlsx_bytes(), "a.xlsx")
    assert "Sheet: Budget" in pages[0]["text"] and "Laptop | 1200" in pages[0]["text"]
    pages, total = extractors.extract_pages(text_pdf(3), "a.pdf")
    assert total == 3 and [p["page"] for p in pages] == [1, 2, 3]


# ── upload hardening ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("name,data", [
    ("fake.pdf", b"MZ this is really a program"),
    ("fake.docx", b"just some plain text pretending"),
    ("binary.txt", b"hello\x00\x01\x02 binary"),
    ("notoffice.xlsx", None),   # a real zip file that lacks the Office parts (built below)
])
def test_content_must_match_the_extension(name, data):
    if data is None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("hello.txt", "x")
        data = buffer.getvalue()
    with pytest.raises(UnsupportedMediaError):
        extractors.extract_pages(data, name)


def test_zip_bombs_and_huge_pdfs_are_rejected(monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "<w/>")
        archive.writestr("padding.bin", b"0" * 5_000_000)          # compresses to almost nothing
    monkeypatch.setattr(extractors, "MAX_UNZIPPED_BYTES", 1_000_000)
    with pytest.raises(UnprocessableError, match="unreasonable size"):
        extractors.extract_pages(buffer.getvalue(), "bomb.docx")
    monkeypatch.setattr(extractors, "MAX_PDF_PAGES", 2)
    with pytest.raises(UnprocessableError, match="3 pages"):
        extractors.extract_pages(text_pdf(3), "big.pdf")


# ── OCR ──────────────────────────────────────────────────────────────────────
def test_scanned_pdf_gets_a_clear_message_when_ocr_is_off(monkeypatch):
    monkeypatch.setattr(extractors, "OCR_ENABLED", False)
    with pytest.raises(UnprocessableError, match="OCR is switched off"):
        extractors.extract_pages(scanned_pdf(), "scan.pdf")


def test_ocr_switched_on_but_tesseract_missing(monkeypatch):
    monkeypatch.setattr(extractors, "OCR_ENABLED", True)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(UnprocessableError, match="Tesseract is not installed"):
        extractors.extract_pages(scanned_pdf(), "scan.pdf")


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract is not installed on this machine")
def test_real_ocr_reads_a_scanned_pdf(monkeypatch):
    monkeypatch.setattr(extractors, "OCR_ENABLED", True)
    pages, total = extractors.extract_pages(scanned_pdf(), "scan.pdf")
    assert total == 1 and "thirty days" in pages[0]["text"].lower()


def test_ocr_only_runs_on_pages_without_text_and_respects_the_page_cap(monkeypatch):
    calls = []
    monkeypatch.setattr(extractors, "OCR_ENABLED", True)
    monkeypatch.setattr(extractors, "ocr_available", lambda: True)
    monkeypatch.setattr(extractors, "_ocr_page", lambda page: calls.append(1) or "recognised text")
    pages, _ = extractors.extract_pages(text_pdf(2), "text.pdf")
    assert calls == [] and len(pages) == 2                          # pages with a text layer are never OCR'd
    monkeypatch.setattr(extractors, "OCR_MAX_PAGES", 0)
    with pytest.raises(UnprocessableError):
        extractors.extract_pages(scanned_pdf(), "scan.pdf")
    assert calls == []


# ── legacy data (before accounts existed) is migrated, not lost ──────────────
def test_old_registry_and_chunks_move_to_the_public_owner(tmp_path):
    path = tmp_path / "legacy"
    first = KnowledgeBase.open(path=str(path), embedder=FakeEmbedder())
    text = "Legacy handbook: the notice period for resigning is 30 days for every employee."
    vectors = first.embedder.encode([text])
    first.collection.add(ids=["handbook.pdf_c0"], documents=[text], embeddings=[vectors[0].tolist()],
                         metadatas=[{"doc_name": "handbook.pdf", "page": 1}])          # no owner, old-style id
    (path / "registry.json").write_text(json.dumps({
        "documents": [{"name": "handbook.pdf", "uploaded_at": "01 Jan 2026", "chunks": 1, "pages": 1, "summary": "Old."}],
        "counters": {"questions_asked": 7, "comparisons_done": 2, "reports_generated": 1},
        "recent_questions": ["old question"],
    }))
    reopened = KnowledgeBase.open(path=str(path), embedder=FakeEmbedder())
    stats = reopened.store.stats("public")
    assert [d["name"] for d in stats["documents"]] == ["handbook.pdf"] and stats["questions_asked"] == 7
    assert stats["recent_questions"] == ["old question"]
    assert reopened.collection.get(ids=["handbook.pdf_c0"], include=["metadatas"])["metadatas"][0]["owner"] == "public"
    assert reopened.retrieve("notice period resigning", plan_with_llm=False).hits[0]["doc_name"] == "handbook.pdf"


# ── background uploads ───────────────────────────────────────────────────────
@pytest.fixture
def client(kb, tmp_path, monkeypatch):
    monkeypatch.setattr(report, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(main, "RATE_LIMIT_PER_MIN", 0)
    monkeypatch.setattr(main, "_accounts", None)
    for name in ("APP_ACCESS_KEY", "ENABLE_ACCOUNTS"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(main.app) as test_client:
        yield test_client


def wait_for(client, job_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/uploads/{job_id}").json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_background_upload_reports_progress_and_finishes(client):
    response = client.post("/uploads", files={"file": ("handbook.txt", HANDBOOK.encode(), "text/plain")})
    assert response.status_code == 202
    job = wait_for(client, response.json()["job_id"])
    assert job["status"] == "done" and job["percent"] == 100 and job["result"]["chunks"] >= 1
    assert client.get("/stats").json()["total_documents"] == 1


def test_background_upload_failure_is_reported_with_its_reason(client):
    job = wait_for(client, client.post("/uploads", files={"file": ("broken.pdf", b"%PDF-1.4 garbage", "application/pdf")}).json()["job_id"])
    assert job["status"] == "error" and job["status_code"] == 422 and "could not be read" in job["error"]


def test_bad_files_are_rejected_immediately_without_a_job(client):
    assert client.post("/uploads", files={"file": ("x.exe", b"x", "application/octet-stream")}).status_code == 415
    assert client.post("/uploads", files={"file": ("empty.txt", b"", "text/plain")}).status_code == 400
    assert client.get("/uploads/does-not-exist").status_code == 404


def test_progress_callback_sees_every_stage(kb):
    seen = []
    kb.add_document(HANDBOOK.encode(), "handbook.txt", progress=lambda stage, pct: seen.append((stage, pct)))
    assert seen[0][0] == "Reading the file" and seen[-1] == ("Done", 100)
    assert [pct for _, pct in seen] == sorted(pct for _, pct in seen)           # never goes backwards
    assert any(stage.startswith("Embedding passages") for stage, _ in seen)


# ── reranker ─────────────────────────────────────────────────────────────────
class ReverseReranker:
    def score(self, query, passages):
        return [float(i) for i in range(len(passages))]           # prefers the LAST candidate


class BrokenReranker:
    def score(self, query, passages):
        raise RuntimeError("model could not be downloaded")


def test_reranker_reorders_candidates_and_records_scores(kb):
    kb.add_document(HANDBOOK.encode(), "handbook.txt")
    candidates = [{"id": str(i), "text": f"t{i}"} for i in range(4)]
    kb.reranker = ReverseReranker()
    ranked = kb.rerank("q", candidates)
    assert [c["id"] for c in ranked] == ["3", "2", "1", "0"] and ranked[0]["rerank"] == 3.0


def test_retrieval_uses_the_reranker_and_survives_its_failure(kb):
    kb.add_document(HANDBOOK.encode(), "handbook.txt")
    kb.add_document(b"Parking permits are issued on Mondays by the front desk staff.", "parking.txt")
    plain = kb.retrieve("notice period resigning leave", plan_with_llm=False)
    kb.reranker = ReverseReranker()
    reranked = kb.retrieve("notice period resigning leave", plan_with_llm=False)
    assert "rerank" in reranked.hits[0] and "rerank" not in plain.hits[0]
    kb.reranker = BrokenReranker()
    survived = kb.retrieve("notice period resigning leave", plan_with_llm=False)
    assert [h["id"] for h in survived.hits] == [h["id"] for h in plain.hits] and kb.reranker is None


# ── sources, tokens, logging, privacy ────────────────────────────────────────
def test_citations_carry_the_source_passage(fake_llm):
    hits = [{"doc_name": "handbook.txt", "page": 1, "text": "Employees must give 30 days notice."}]
    assert resolve_citations("x", hits)[0]["passage"] == "Employees must give 30 days notice."
    fake_llm.fail_chat = RuntimeError("down")
    assert resolve_citations("x", hits)[0]["passage"] == "Employees must give 30 days notice."


def test_token_cache_is_cleaned_when_documents_are_removed(kb):
    kb.add_document(HANDBOOK.encode(), "handbook.txt")
    assert len(kb._tokens) == kb.chunk_count
    kb.delete_document("handbook.txt")
    assert kb._tokens == {}


def test_every_response_has_a_request_id_and_logs_carry_it(client, caplog):
    caplog.set_level(logging.INFO, logger="knowledgeai")
    echoed = client.get("/stats", headers={"X-Request-ID": "trace-1234"})
    assert echoed.headers["X-Request-ID"] == "trace-1234"
    assert any("trace-1234" in record.getMessage() for record in caplog.records)
    replaced = client.get("/stats", headers={"X-Request-ID": "bad id with spaces!"}).headers["X-Request-ID"]
    assert replaced != "bad id with spaces!" and len(replaced) == 12


def test_json_log_format_is_valid_json():
    record = logging.LogRecord("knowledgeai", logging.INFO, __file__, 1, "hello %s", ("world",), None)
    record.request_id = "abc"
    parsed = json.loads(main._JsonFormatter().format(record))
    assert parsed["message"] == "hello world" and parsed["request_id"] == "abc" and parsed["level"] == "INFO"


def test_question_text_is_not_stored_when_disabled(kb, monkeypatch):
    monkeypatch.setattr(store, "STORE_RECENT_QUESTIONS", False)
    kb.store.log_question("public", "a private question")
    stats = kb.store.stats("public")
    assert stats["questions_asked"] == 1 and stats["recent_questions"] == []
