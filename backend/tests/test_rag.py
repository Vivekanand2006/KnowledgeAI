import json

import pytest

from citation_resolver import resolve_citations
from errors import BadRequestError, NotFoundError, UnprocessableError, UnsupportedMediaError
from llm import LLMError
from rag import NOT_FOUND_TEXT, KnowledgeBase, reciprocal_rank_fusion
from tests.conftest import HANDBOOK, FakeEmbedder


def upload(kb, name="handbook.txt", text=HANDBOOK):
    return kb.add_document(text.encode(), name)


def events(kb, question, history=None, doc=None):
    return list(kb._events(question, history, doc, "public"))


# ── ingestion ────────────────────────────────────────────────────────────────
def test_upload_indexes_and_summarises(kb):
    result = upload(kb)
    assert result["status"] == "ready" and result["chunks"] >= 1 and result["summary"] == "A short summary."
    assert kb.store.stats()["total_documents"] == 1


def test_reupload_replaces_instead_of_duplicating(kb):
    first = upload(kb)
    second = upload(kb)
    assert second["replaced"] is True
    assert kb.chunk_count == first["chunks"]
    assert kb.collection.count() == first["chunks"]


def test_unsupported_and_corrupt_files(kb):
    with pytest.raises(UnsupportedMediaError):
        kb.add_document(b"x", "tool.exe")
    with pytest.raises(UnprocessableError):
        kb.add_document(b"%PDF-not really", "broken.pdf")
    with pytest.raises(UnprocessableError):
        kb.add_document(b"   ", "blank.txt")


def test_state_survives_restart(tmp_path, fake_llm):
    path = str(tmp_path / "persist")
    first = KnowledgeBase.open(path=path, embedder=FakeEmbedder())
    first.add_document(HANDBOOK.encode(), "handbook.txt")
    first.store.log_question("public", "What is leave?")

    second = KnowledgeBase.open(path=path, embedder=FakeEmbedder())
    stats = second.store.stats()
    assert [d["name"] for d in stats["documents"]] == ["handbook.txt"]
    assert stats["documents"][0]["summary"] == "A short summary."
    assert stats["questions_asked"] == 1
    assert second.get_doc_text("handbook.txt") == HANDBOOK
    assert second.chunk_count == first.chunk_count


def test_delete_one_and_clear(kb):
    upload(kb, "a.txt")
    upload(kb, "b.txt", "Completely different text about parking and bicycles for visitors.")
    kb.delete_document("a.txt")
    assert kb.list_doc_names() == ["b.txt"]
    assert all(c["doc_name"] == "b.txt" for c in kb._index("public").chunks)
    with pytest.raises(NotFoundError):
        kb.delete_document("a.txt")
    kb.clear()
    assert kb.chunk_count == 0 and kb.collection.count() == 0 and kb.store.stats()["total_documents"] == 0


# ── retrieval ────────────────────────────────────────────────────────────────
def test_retrieval_finds_the_right_chunk_and_cosine_math_is_correct(kb):
    upload(kb)
    result = kb.retrieve("annual leave days carried forward", plan_with_llm=False)
    assert "Annual leave is 24 days" in result.hits[0]["text"]
    exact = kb.retrieve(kb._index("public").chunks[0]["text"], plan_with_llm=False)
    assert exact.best_cosine == pytest.approx(1.0, abs=1e-3)   # squared-L2 -> cosine conversion


def test_document_filter(kb):
    upload(kb, "a.txt")
    upload(kb, "b.txt", "Parking rules: visitors may park in lot B for two hours only.")
    result = kb.retrieve("notice period resign", doc_name="b.txt", plan_with_llm=False)
    assert all(h["doc_name"] == "b.txt" for h in result.hits)
    with pytest.raises(NotFoundError):
        kb.retrieve("anything", doc_name="missing.txt")


def test_rrf_rewards_agreement_between_lists():
    a, b, c = ({"id": x, "text": x, "doc_name": "d", "page": 1} for x in "abc")
    fused = reciprocal_rank_fusion([(1.0, [a, b]), (1.0, [c, b])])
    assert fused[0]["id"] == "b"


def test_no_documents_is_a_clear_error(kb):
    with pytest.raises(BadRequestError):
        events(kb, "hello?")


# ── answering ────────────────────────────────────────────────────────────────
def test_stream_event_order(kb, fake_llm):
    upload(kb)
    lines = list(kb.stream_answer("What is the notice period for resigning?"))
    kinds = [json.loads(l[6:])["type"] for l in lines if not l.startswith("data: [DONE]")]
    assert kinds[0] == "confidence" and kinds[-1] == "citations" and "text" in kinds
    assert lines[-1] == "data: [DONE]\n\n"


def test_cache_hit_then_invalidated_by_upload(kb, fake_llm):
    upload(kb)
    q = "What is the notice period for resigning?"
    assert kb.answer_question(q)["from_cache"] is False
    assert kb.answer_question(q)["from_cache"] is True
    assert fake_llm.count("stream") == 1
    upload(kb, "other.txt", "A new document changes the knowledge base.")
    assert kb.answer_question(q)["from_cache"] is False          # stale answer must not be served


def test_follow_ups_never_use_the_cache(kb, fake_llm):
    upload(kb)
    q = "What is the notice period for resigning?"
    kb.answer_question(q)
    history = [{"role": "user", "content": "Tell me about leave"}, {"role": "assistant", "content": "24 days."}]
    assert kb.answer_question(q, history)["from_cache"] is False


def test_irrelevant_question_skips_the_llm(kb, fake_llm):
    upload(kb)
    result = kb.answer_question("zebra quantum helicopter xylophone")
    assert result["answer"] == NOT_FOUND_TEXT and result["citations"] == []
    assert fake_llm.count("stream") == 0


def test_llm_failure_becomes_an_error_event(kb, fake_llm):
    upload(kb)
    fake_llm.fail_stream = LLMError("The AI service is busy.", 429)
    lines = list(kb.stream_answer("What is the notice period for resigning?"))
    payloads = [json.loads(l[6:]) for l in lines if l.startswith("data: {")]
    assert payloads[-1] == {"type": "error", "content": "The AI service is busy."}
    assert lines[-1] == "data: [DONE]\n\n"


def test_failed_answers_are_not_cached(kb, fake_llm):
    upload(kb)
    fake_llm.fail_stream = LLMError("boom", 502)
    list(kb.stream_answer("What is the notice period for resigning?"))
    fake_llm.fail_stream = None
    assert kb.answer_question("What is the notice period for resigning?")["from_cache"] is False


def test_query_planning_failure_falls_back_to_plain_search(kb, fake_llm):
    upload(kb)
    fake_llm.fail_chat = LLMError("down", 502)
    result = kb.retrieve("notice period resign")
    assert result.queries == ["notice period resign"] and result.hits


# ── citation verification ────────────────────────────────────────────────────
HITS = [{"doc_name": "handbook.txt", "page": 1, "text": "Employees must give 30 days notice before resigning."},
        {"doc_name": "other.txt", "page": 2, "text": "Parking is free."}]


def test_citations_mark_cited_sources_and_reject_invented_quotes(fake_llm):
    fake_llm.verdict = {"status": "verified", "confidence": 95, "quote": "a quote that is not in the source", "reason": "ok"}
    results = resolve_citations("30 days [handbook.txt, Page 1].", HITS)
    assert [r["cited"] for r in results] == [True, False]
    assert all(r["exact_quote"] == "" and r["confidence"] <= 75 for r in results)


def test_real_quotes_are_kept(fake_llm):
    fake_llm.verdict = {"status": "verified", "confidence": 95, "quote": "30 days notice", "reason": "ok"}
    assert resolve_citations("x", HITS)[0]["exact_quote"] == "30 days notice"


def test_verifier_failure_degrades_gracefully(fake_llm):
    fake_llm.fail_chat = LLMError("down", 502)
    results = resolve_citations("x", HITS)
    assert [r["status"] for r in results] == ["unverified", "unverified"]
    assert fake_llm.count("chat") == 1      # one call for all sources, not one per source


# ── JSON extraction from model replies ───────────────────────────────────────
def test_extract_json_skips_stray_fragments():
    from llm import extract_json
    text = 'Checking sources [1] and [2]. Result: [{"source": 1, "status": "verified"}]'
    assert extract_json(text) == [{"source": 1, "status": "verified"}]
    assert extract_json('Here you go: {"standalone": "x"} done') == {"standalone": "x"}
    assert extract_json("no json here") is None
    assert extract_json("only [1, 2]") == [1, 2]          # falls back to the first valid value
