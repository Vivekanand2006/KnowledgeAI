"""Shared test fixtures: a fake embedder and a fake LLM so tests run offline and fast."""

import hashlib
import json
import os
import re
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WARMUP_EMBEDDINGS"] = "false"
os.environ.setdefault("GROQ_API_KEY", "test-key")

import llm  # noqa: E402
import rag  # noqa: E402

DIM = 512


class FakeEmbedder:
    """Deterministic bag-of-words hashing embedder. Texts that share words get similar unit vectors."""

    def encode(self, texts):
        texts = list(texts)
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in re.findall(r"[a-z0-9]+", text.lower()):
                out[row, int(hashlib.md5(token.encode()).hexdigest(), 16) % DIM] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1.0, norms)

    def warm_up(self):
        pass


class FakeLLM:
    """Records calls and returns canned replies shaped like the real prompts expect."""

    def __init__(self):
        self.calls = []
        self.answer = "The notice period is 30 days [handbook.txt, Page 1]."
        self.fail_stream = None
        self.fail_chat = None
        self.verdict = {"status": "verified", "confidence": 92, "quote": "", "reason": "Supported."}

    def chat(self, messages, **kwargs):
        content = messages[-1]["content"]
        self.calls.append(("chat", kwargs.get("operation")))
        if self.fail_chat:
            raise self.fail_chat
        if "Summarize this document" in content:
            return "A short summary."
        if "search queries" in content:
            return json.dumps({"standalone": "what is the notice period", "alternatives": ["notice period length"]})
        if "citation checker" in content:
            count = content.count("<source id=")
            return json.dumps([{"source": i + 1, **self.verdict} for i in range(count)])
        return "Generated text."

    def stream(self, messages, **kwargs):
        self.calls.append(("stream", kwargs.get("operation")))
        if self.fail_stream:
            raise self.fail_stream
        for word in self.answer.split(" "):
            yield word + " "

    def count(self, kind):
        return sum(1 for k, _ in self.calls if k == kind)


@pytest.fixture
def fake_llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(llm, "chat", fake.chat)
    monkeypatch.setattr(llm, "stream", fake.stream)
    monkeypatch.setattr(llm, "is_configured", lambda: True)
    return fake


@pytest.fixture
def kb(tmp_path, fake_llm):
    knowledge_base = rag.KnowledgeBase.open(path=str(tmp_path / "data"), embedder=FakeEmbedder())
    rag.set_kb(knowledge_base)
    yield knowledge_base
    rag.set_kb(None)


HANDBOOK = (
    "Employees must give 30 days notice before resigning from the company.\n\n"
    "Annual leave is 24 days per year and unused leave can be carried forward for six months.\n\n"
    "The office is closed on public holidays. Remote work is allowed on Fridays with manager approval."
)
