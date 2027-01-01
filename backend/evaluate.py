"""
evaluate.py — measure retrieval (and optionally answer) quality with the SAME code the app uses.

  python evaluate.py                    index eval/sample_handbook.txt in a temporary store and evaluate it
  python evaluate.py --live             evaluate the documents currently indexed by the app (public owner)
  python evaluate.py --rerank           also test the cross-encoder reranker (downloads a model once)
  python evaluate.py --answers          also generate real answers with Groq and check them (uses API quota)
  python evaluate.py --no-expansion     skip the LLM query-expansion variant (no Groq key needed)
  python evaluate.py --document-file my.pdf --questions eval/private/my_questions.json

Question types: exact, paraphrase, keyword (each has an "answer" string or list) and unanswerable (no answer exists).
Retrieval: a chunk is relevant if it contains an answer string (case- and whitespace-insensitive);
           metrics are Hit@3 and MRR@10, overall and by question type.
Refusals:  for unanswerable questions, how often the retrieval gate declines, and (with --answers)
           how often the model itself says it cannot find the answer.
Answers:   (--answers) the generated answer contains an expected string, and a cited source contains it too.

Keep questions about private documents in eval/private/ (git-ignored), never in the repo.
With a small question set, a difference of one question is noise.
"""

import argparse
import json
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import llm
import rag
from rag import ALT_WEIGHT, NOT_FOUND_TEXT, RERANK_CANDIDATES, TOP_K, reciprocal_rank_fusion

ROOT = Path(__file__).resolve().parent
DEFAULT_QUESTIONS = ROOT / "eval" / "questions.json"
DEFAULT_DOCUMENT = ROOT / "eval" / "sample_handbook.txt"
DEFAULT_RESULTS = ROOT / "eval" / "results.json"
ANSWERABLE_TYPES = {"exact", "paraphrase", "keyword"}
QUESTION_TYPES = ANSWERABLE_TYPES | {"unanswerable"}
RANK_CUTOFF = 10


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def load_questions(path) -> list:
    with Path(path).open(encoding="utf-8") as handle:
        questions = json.load(handle)
    if not isinstance(questions, list) or not questions:
        raise ValueError("The questions file must contain a non-empty JSON list.")
    for number, item in enumerate(questions, 1):
        if item.get("type") not in QUESTION_TYPES:
            raise ValueError(f"Question {number}: type must be one of {sorted(QUESTION_TYPES)}.")
        if not isinstance(item.get("q"), str) or not item["q"].strip():
            raise ValueError(f"Question {number}: needs a non-empty 'q'.")
        if item["type"] == "unanswerable":
            item["answer"] = []
            continue
        answers = item.get("answer")
        answers = [answers] if isinstance(answers, str) else answers
        if not answers or any(not isinstance(a, str) or not a.strip() for a in answers):
            raise ValueError(f"Question {number}: 'answer' must be a string or a list of strings.")
        item["answer"] = [_normalize(a) for a in answers]
    return questions


def _is_hit(hit: dict, answers: list) -> bool:
    text = _normalize(hit["text"])
    return any(answer in text for answer in answers)


def _score(ranking: list, answers: list) -> dict:
    first = next((rank for rank, hit in enumerate(ranking[:RANK_CUTOFF], 1) if _is_hit(hit, answers)), None)
    return {
        "hit_at_3": any(_is_hit(hit, answers) for hit in ranking[:3]),
        "reciprocal_rank": 1.0 / first if first else 0.0,
        "first_relevant_rank": first,
    }


def _summarize(scores: list) -> dict:
    n = len(scores)
    return {"questions": n,
            "hit_at_3": sum(s["hit_at_3"] for s in scores) / n,
            "mrr_at_10": sum(s["reciprocal_rank"] for s in scores) / n}


def rankings_for(kb, question: str, doc_name=None, expansion=True, rerank=False) -> dict:
    """The rankings each retrieval strategy produces for one question."""
    lists = kb.candidate_lists([question], doc_name)
    semantic = next(h for kind, _, h in lists if kind == "semantic")
    keyword = next(h for kind, _, h in lists if kind == "bm25")
    fused = reciprocal_rank_fusion([(1.0, semantic), (1.0, keyword)])
    result = {"semantic_only": semantic, "bm25_only": keyword, "hybrid_rrf": fused}
    if expansion:
        _, alternatives = kb._plan_queries(question, [])
        all_lists = kb.candidate_lists([question] + alternatives, doc_name)
        result["hybrid_rrf_expanded"] = reciprocal_rank_fusion(
            [(1.0 if idx == 0 else ALT_WEIGHT, hits) for _, idx, hits in all_lists]
        )
        result["_alternatives"] = alternatives
    if rerank and kb.reranker:
        head = fused[:max(RERANK_CANDIDATES, TOP_K)]
        result["hybrid_rrf_reranked"] = kb.rerank(question, head) + fused[len(head):]
    return result


def run_evaluation(kb, questions: list, doc_name=None, expansion=True, rerank=False) -> dict:
    answerable = [q for q in questions if q["type"] in ANSWERABLE_TYPES]
    by_mode, by_type, details = defaultdict(list), defaultdict(lambda: defaultdict(list)), []
    for item in answerable:
        rankings = rankings_for(kb, item["q"], doc_name, expansion, rerank)
        alternatives = rankings.pop("_alternatives", [])
        row = {"question": item["q"], "type": item["type"], "first_relevant_rank": {}, "alternatives": alternatives}
        for mode, ranking in rankings.items():
            score = _score(ranking, item["answer"])
            by_mode[mode].append(score)
            by_type[item["type"]][mode].append(score)
            row["first_relevant_rank"][mode] = score["first_relevant_rank"]
        details.append(row)

    modes = list(by_mode)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "chunks": kb.chunk_count,
        "documents": kb.list_doc_names(),
        "question_count": len(questions),
        "answerable_count": len(answerable),
        "expansion_enabled": expansion,
        "reranker_active": bool(rerank and kb.reranker),
        "metrics": {m: _summarize(by_mode[m]) for m in modes},
        "metrics_by_type": {t: {m: _summarize(by_type[t][m]) for m in modes} for t in sorted(by_type)},
        "misses_in_top3": [d["question"] for d in details
                           if not (d["first_relevant_rank"].get("hybrid_rrf") or 99) <= 3],
        "refusal": run_refusal_check(kb, questions, doc_name),
        "question_details": details,
        "note": "Relevance = chunk contains an answer string. Small sample: treat differences of one question as noise.",
    }


def run_refusal_check(kb, questions: list, doc_name=None) -> dict:
    """How often does the retrieval gate itself decline a question that has no answer in the documents?"""
    unanswerable = [q for q in questions if q["type"] == "unanswerable"]
    if not unanswerable:
        return {}
    rows = []
    for item in unanswerable:
        result = kb.retrieve(item["q"], doc_name=doc_name, plan_with_llm=False)
        rows.append({"question": item["q"], "declined_by_gate": not result.relevant, "best_cosine": round(result.best_cosine, 3)})
    return {
        "questions": len(rows),
        "declined_by_gate": sum(r["declined_by_gate"] for r in rows) / len(rows),
        "details": rows,
        "note": "Topically related questions usually pass the gate; the model's own refusal is measured with --answers.",
    }


def run_answer_evaluation(kb, questions: list, limit: int | None = None) -> dict:
    """Generate real answers (needs GROQ_API_KEY) and check them. Uses API quota: one answer per question."""
    chosen = questions[:limit] if limit else questions
    answerable_ok = cited_ok = refused_ok = total_answerable = total_unanswerable = 0
    rows = []
    for item in chosen:
        kb._cache.clear()   # measure the model, not the answer cache
        reply = kb.answer_question(item["q"])
        text = _normalize(reply["answer"])
        if item["type"] == "unanswerable":
            total_unanswerable += 1
            declined = _normalize(NOT_FOUND_TEXT) in text or "couldn't find" in text or "could not find" in text
            refused_ok += declined
            rows.append({"question": item["q"], "type": "unanswerable", "declined": declined})
        else:
            total_answerable += 1
            correct = any(a in text for a in item["answer"])
            sourced = any(c.get("cited") and any(a in _normalize(c.get("passage", "")) for a in item["answer"])
                          for c in reply["citations"])
            answerable_ok += correct
            cited_ok += sourced
            rows.append({"question": item["q"], "type": item["type"], "answer_correct": correct, "cited_source_has_answer": sourced})
    return {
        "answerable_questions": total_answerable,
        "answer_contains_expected": answerable_ok / total_answerable if total_answerable else None,
        "cited_source_contains_expected": cited_ok / total_answerable if total_answerable else None,
        "unanswerable_questions": total_unanswerable,
        "model_declined_unanswerable": refused_ok / total_unanswerable if total_unanswerable else None,
        "details": rows,
        "note": "Answer correctness is a substring check, so a correct answer phrased differently counts as wrong.",
    }


def print_report(results: dict) -> None:
    print(f"\nDocuments: {', '.join(results['documents'])}  |  chunks: {results['chunks']}  |  "
          f"questions: {results['question_count']} ({results['answerable_count']} answerable)")
    print(f"\n{'Mode':24}{'Hit@3':>8}{'MRR@10':>9}")
    for mode, m in results["metrics"].items():
        print(f"{mode:24}{m['hit_at_3'] * 100:7.1f}%{m['mrr_at_10']:9.3f}")
    print("\nHit@3 by question type")
    for qtype, modes in results["metrics_by_type"].items():
        print(f"  {qtype:11}" + "  ".join(f"{m}={v['hit_at_3'] * 100:.0f}%" for m, v in modes.items()))
    if results["misses_in_top3"]:
        print("\nQuestions where hybrid_rrf missed the top 3:")
        for question in results["misses_in_top3"]:
            print(f"  - {question}")
    refusal = results.get("refusal")
    if refusal:
        print(f"\nUnanswerable questions: {refusal['questions']}  |  declined by the retrieval gate: {refusal['declined_by_gate'] * 100:.0f}%")
    answers = results.get("answers")
    if answers:
        print("\nAnswer quality (real model)")
        for label, key in [("answer contains expected text", "answer_contains_expected"),
                           ("a cited source contains it", "cited_source_contains_expected"),
                           ("model declined unanswerable", "model_declined_unanswerable")]:
            if answers.get(key) is not None:
                print(f"  {label:32}{answers[key] * 100:5.1f}%")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", default=str(DEFAULT_QUESTIONS))
    parser.add_argument("--document-file", default=str(DEFAULT_DOCUMENT))
    parser.add_argument("--live", action="store_true", help="use the app's current index instead of a temporary one")
    parser.add_argument("--no-expansion", action="store_true", help="skip the LLM query-expansion variant")
    parser.add_argument("--rerank", action="store_true", help="also evaluate the cross-encoder reranker")
    parser.add_argument("--answers", action="store_true", help="also generate and check real answers (uses Groq)")
    parser.add_argument("--limit", type=int, default=None, help="with --answers: only the first N questions")
    parser.add_argument("--output", default=str(DEFAULT_RESULTS))
    args = parser.parse_args()

    questions = load_questions(args.questions)
    expansion = not args.no_expansion and llm.is_configured()
    if not args.no_expansion and not expansion:
        print("GROQ_API_KEY not set: skipping the query-expansion variant.")
    if args.answers and not llm.is_configured():
        raise SystemExit("--answers needs GROQ_API_KEY.")

    def evaluate(kb):
        if not kb.chunk_count:
            raise SystemExit("Nothing is indexed. Upload documents in the app, or omit --live.")
        if args.rerank and not kb.reranker:
            from reranker import FastEmbedReranker

            kb.reranker = FastEmbedReranker()
        results = run_evaluation(kb, questions, expansion=expansion, rerank=args.rerank)
        if args.answers:
            results["answers"] = run_answer_evaluation(kb, questions, args.limit)
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print_report(results)
        print(f"\nSaved to {args.output}")

    if args.live:
        evaluate(rag.get_kb())
    else:
        document = Path(args.document_file)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            kb = rag.KnowledgeBase.open(path=tmp)
            kb.add_document(document.read_bytes(), document.name, summarize=False)
            evaluate(kb)


if __name__ == "__main__":
    main()
