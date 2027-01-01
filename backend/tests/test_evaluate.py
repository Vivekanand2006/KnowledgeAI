from pathlib import Path

import pytest

import evaluate
import rag
from tests.conftest import FakeEmbedder

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "eval" / "sample_handbook.txt"
QUESTIONS = ROOT / "eval" / "questions.json"


def norm(text):
    return " ".join(text.casefold().split())


@pytest.fixture
def sample_kb(tmp_path, fake_llm):
    kb = rag.KnowledgeBase.open(path=str(tmp_path / "eval"), embedder=FakeEmbedder())
    kb.add_document(DOC.read_bytes(), DOC.name, summarize=False)
    return kb


def test_eval_dataset_is_consistent():
    questions = evaluate.load_questions(QUESTIONS)
    doc = norm(DOC.read_text(encoding="utf-8"))
    answerable = [q for q in questions if q["type"] != "unanswerable"]
    assert len(questions) >= 45 and sum(q["type"] == "unanswerable" for q in questions) >= 10
    for item in answerable:                      # every expected answer really exists in the sample document
        assert any(a in doc for a in item["answer"]), item["q"]
    for item in questions:
        if item["type"] == "unanswerable":
            assert not item["answer"]


def test_question_file_validation(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('[{"type": "exact", "q": "no answer here"}]')
    with pytest.raises(ValueError, match="answer"):
        evaluate.load_questions(bad)
    bad.write_text('[{"type": "mystery", "q": "x", "answer": "y"}]')
    with pytest.raises(ValueError, match="type"):
        evaluate.load_questions(bad)


def test_evaluation_runs_end_to_end(sample_kb):
    results = evaluate.run_evaluation(sample_kb, evaluate.load_questions(QUESTIONS))
    assert set(results["metrics"]) == {"semantic_only", "bm25_only", "hybrid_rrf", "hybrid_rrf_expanded"}
    assert results["chunks"] >= 30                                  # big enough that "top 3" is a real test
    assert results["answerable_count"] == 35
    assert results["metrics"]["hybrid_rrf"]["hit_at_3"] >= 0.5      # pipeline sanity only; real quality: run evaluate.py
    assert 0 <= results["metrics"]["bm25_only"]["mrr_at_10"] <= 1
    assert results["refusal"]["questions"] == 10 and 0 <= results["refusal"]["declined_by_gate"] <= 1


class PreferLongestReranker:
    def score(self, query, passages):
        return [float(len(p)) for p in passages]


def test_reranker_variant_is_reported_only_when_active(sample_kb):
    questions = evaluate.load_questions(QUESTIONS)
    assert "hybrid_rrf_reranked" not in evaluate.run_evaluation(sample_kb, questions, rerank=True)["metrics"]
    sample_kb.reranker = PreferLongestReranker()
    results = evaluate.run_evaluation(sample_kb, questions, rerank=True)
    assert results["reranker_active"] is True and "hybrid_rrf_reranked" in results["metrics"]


def test_answer_evaluation_checks_answers_sources_and_refusals(sample_kb, fake_llm):
    questions = evaluate.load_questions(QUESTIONS)
    fake_llm.answer = "Core hours are 10:00 to 16:00 [sample_handbook.txt, Page 1]."
    chosen = [q for q in questions if q["q"] == "What are the core working hours?"] + \
             [q for q in questions if q["type"] == "unanswerable"][:1]
    result = evaluate.run_answer_evaluation(sample_kb, chosen)
    assert result["answer_contains_expected"] == 1.0
    assert result["unanswerable_questions"] == 1
    assert result["model_declined_unanswerable"] in (0.0, 1.0)
    fake_llm.answer = rag.NOT_FOUND_TEXT
    result = evaluate.run_answer_evaluation(sample_kb, [q for q in questions if q["type"] == "unanswerable"][:3])
    assert result["model_declined_unanswerable"] == 1.0
