"""reranker.py — optional cross-encoder that re-orders the best search candidates.

A cross-encoder reads the question and a passage *together*, so it judges relevance more
precisely than comparing two separately computed vectors. It is slower, so it only sees the
top handful of candidates. Enable with RERANKER_ENABLED=true (downloads a ~80 MB model once).
"""

import logging
import threading

logger = logging.getLogger(__name__)

RERANKER_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"


class FastEmbedReranker:
    def __init__(self, model_name: str = RERANKER_MODEL):
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()

    def _get(self):
        if self._model is None:
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            logger.info("Loading reranker model %s ...", self.model_name)
            self._model = TextCrossEncoder(model_name=self.model_name, threads=1)
        return self._model

    def score(self, query: str, passages: list[str]) -> list[float]:
        """One relevance score per passage (higher is better)."""
        with self._lock:
            return [float(score) for score in self._get().rerank(query, passages)]
