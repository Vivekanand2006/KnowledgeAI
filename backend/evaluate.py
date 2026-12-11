"""Evaluate semantic, BM25, current hybrid, and RRF retrieval rankings."""

import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

import rag


ROOT = Path(__file__).resolve().parent
QUESTIONS_PATH = ROOT / "eval_questions.json"
RESULTS_PATH = ROOT / "eval_results.json"
QUESTION_TYPES = {"exact", "paraphrase", "keyword"}
RANK_CUTOFF = 10
BM25_CUTOFF = 8
RRF_K = 60


def _normalize(text):
    return " ".join(text.casefold().split())


def _chunk_key(hit):
    return hit["doc_name"], hit["page"], hit["text"]


def _load_questions():
    with QUESTIONS_PATH.open(encoding="utf-8") as questions_file:
        questions = json.load(questions_file)

    if not isinstance(questions, list) or len(questions) != 25:
        raise ValueError("eval_questions.json must contain exactly 25 questions.")

    for number, item in enumerate(questions, 1):
        if not isinstance(item, dict):
            raise ValueError(f"Question {number} must be a JSON object.")
        if item.get("type") not in QUESTION_TYPES:
            raise ValueError(
                f"Question {number} type must be exact, paraphrase, or keyword."
            )
        if not isinstance(item.get("q"), str) or not item["q"].strip():
            raise ValueError(f"Question {number} needs a non-empty q.")
        answers = item.get("answer")
        if isinstance(answers, str):
            answers = [answers]
        if (
            not isinstance(answers, list)
            or not answers
            or any(not isinstance(answer, str) or not answer.strip() for answer in answers)
        ):
            raise ValueError(
                f"Question {number} answer must be a non-empty string or list of strings."
            )
        item["answer"] = [_normalize(answer) for answer in answers]

    return questions


def _hit(text, answers):
    normalized_text = _normalize(text)
    return any(answer in normalized_text for answer in answers)


def _semantic_hits(query_vector):
    count = min(RANK_CUTOFF, len(rag.all_chunks))
    result = rag.collection.query(
        query_embeddings=[query_vector.tolist()],
        n_results=count,
        include=["documents", "metadatas", "distances"],
    )
    return [
        {
            "text": result["documents"][0][index],
            "doc_name": result["metadatas"][0][index]["doc_name"],
            "page": result["metadatas"][0][index]["page"],
            "distance": result["distances"][0][index],
        }
        for index in range(len(result["documents"][0]))
    ]


def _bm25_hits(query, limit=RANK_CUTOFF):
    if rag.bm25_index is None:
        return []
    scores = rag.bm25_index.get_scores(query.split())
    indexes = np.argsort(scores)[::-1][:limit]
    return [
        {
            "text": rag.all_chunks[index]["text"],
            "doc_name": rag.all_chunks[index]["doc_name"],
            "page": rag.all_chunks[index]["page"],
            "distance": 1.0,
        }
        for index in indexes
        if scores[index] > 0
    ]


def _dedupe(hits):
    result = []
    seen = set()
    for hit in hits:
        key = _chunk_key(hit)
        if key not in seen:
            seen.add(key)
            result.append(hit)
    return result


def _rrf(ranked_lists):
    scores = defaultdict(float)
    hits_by_key = {}
    for ranked_list in ranked_lists:
        for rank, hit in enumerate(ranked_list):
            key = _chunk_key(hit)
            scores[key] += 1.0 / (RRF_K + rank + 1)
            hits_by_key[key] = hit
    ordered_keys = sorted(scores, key=scores.get, reverse=True)
    return [hits_by_key[key] for key in ordered_keys]


def _rankings(question, query_vector, use_multiquery):
    semantic = _semantic_hits(query_vector)
    queries = rag._expand_query(question) if use_multiquery else [question]
    bm25_lists = [_bm25_hits(query, BM25_CUTOFF) for query in queries]
    bm25_combined = _dedupe(hit for ranked_list in bm25_lists for hit in ranked_list)

    return {
        "semantic_only": semantic,
        "bm25_only": _bm25_hits(question),
        "hybrid_current": _dedupe(semantic + bm25_combined),
        "hybrid_rrf": _rrf([semantic, _bm25_hits(question, BM25_CUTOFF)]),
        "hybrid_rrf_multiquery": _rrf([semantic] + bm25_lists),
    }


def _score(ranking, answers):
    first_rank = next(
        (rank for rank, hit in enumerate(ranking[:RANK_CUTOFF], 1)
         if _hit(hit["text"], answers)),
        None,
    )
    return {
        "hit_at_3": any(_hit(hit["text"], answers) for hit in ranking[:3]),
        "reciprocal_rank_at_10": 1.0 / first_rank if first_rank else 0.0,
        "first_relevant_rank": first_rank,
    }


def _summarize(scores):
    count = len(scores)
    return {
        "questions": count,
        "hit_at_3": sum(score["hit_at_3"] for score in scores) / count,
        "mrr_at_10": sum(score["reciprocal_rank_at_10"] for score in scores) / count,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-mq",
        action="store_true",
        help="Skip Groq multi-query expansion; RRF multiquery then equals single-query RRF.",
    )
    args = parser.parse_args()

    questions = _load_questions()
    document_names = sorted(rag.doc_texts)
    if not rag.all_chunks:
        raise RuntimeError(
            "No indexed chunks found. Upload the test PDF in the app, then stop the backend."
        )
    if len(document_names) != 1:
        raise RuntimeError(
            f"Expected exactly one indexed document, found {len(document_names)}: "
            f"{document_names}"
        )

    print(f"Evaluating {len(questions)} questions against {document_names[0]}...")
    all_scores = defaultdict(list)
    by_type = defaultdict(lambda: defaultdict(list))
    disagreements = []
    details = []

    for number, item in enumerate(questions, 1):
        vector = rag.embedder.encode([item["q"]], convert_to_numpy=True)[0]
        rankings = _rankings(item["q"], vector, not args.no_mq)
        question_scores = {}
        for mode, ranking in rankings.items():
            score = _score(ranking, item["answer"])
            all_scores[mode].append(score)
            by_type[item["type"]][mode].append(score)
            question_scores[mode] = score

        relevant_ranks = {
            mode: score["first_relevant_rank"]
            for mode, score in question_scores.items()
        }
        if len(set(relevant_ranks.values())) > 1:
            disagreements.append(
                {"question": item["q"], "type": item["type"], "ranks": relevant_ranks}
            )

        details.append(
            {
                "question": item["q"],
                "type": item["type"],
                "first_relevant_rank": relevant_ranks,
            }
        )
        print(f"[{number:02d}/{len(questions)}] {item['q']}")

    modes = list(all_scores)
    summary = {mode: _summarize(all_scores[mode]) for mode in modes}
    type_summary = {
        question_type: {
            mode: _summarize(by_type[question_type][mode])
            for mode in modes
        }
        for question_type in sorted(by_type)
    }

    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "document": document_names[0],
        "chunks": len(rag.all_chunks),
        "question_count": len(questions),
        "multiquery_enabled": not args.no_mq,
        "metrics": summary,
        "metrics_by_type": type_summary,
        "disagreements": disagreements,
        "question_details": details,
    }
    with RESULTS_PATH.open("w", encoding="utf-8") as results_file:
        json.dump(results, results_file, indent=2, ensure_ascii=False)

    print("\nMode                     Hit@3    MRR@10")
    for mode in modes:
        metric = summary[mode]
        print(
            f"{mode:25} {metric['hit_at_3'] * 100:5.1f}%   "
            f"{metric['mrr_at_10']:.3f}"
        )
    print("\nHit@3 by question type")
    for question_type in sorted(type_summary):
        type_metrics = type_summary[question_type]
        print(
            f"{question_type}: "
            + ", ".join(
                f"{mode}={type_metrics[mode]['hit_at_3'] * 100:.1f}%"
                for mode in modes
            )
        )
    print("\nQuestions where methods disagree")
    for item in disagreements:
        print(f"- {item['question']}: {item['ranks']}")
    print(f"\nResults saved to {RESULTS_PATH}")


if __name__ == "__main__":
    main()
