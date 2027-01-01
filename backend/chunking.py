"""
chunking.py — text splitting and tokenising (pure functions, no I/O).

Chunker guarantees
  * no text is ever dropped (short pieces are merged, never discarded)
  * chunks stay near MAX_WORDS so they fit the embedding model's ~256-token window
  * consecutive chunks overlap slightly so facts on a boundary are not lost
"""

import re

MAX_WORDS = 150      # ~200 tokens: safely inside all-MiniLM-L6-v2's 256-token limit
MIN_WORDS = 30       # chunks smaller than this are merged with a neighbour
OVERLAP_WORDS = 25   # words repeated at the start of the next chunk

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“(\[])")
_TOKEN = re.compile(r"[^\W_]+(?:[.,'’/\-][^\W_]+)*", re.UNICODE)
_PART = re.compile(r"[^\W_]+", re.UNICODE)

STOPWORDS = frozenset(
    "a an the and or but if of to in on at by for with from as is are was were be been being "
    "it its this that these those i you he she we they what which who whom do does did has have had "
    "will would can could should may might not no so than then there their them his her our your "
    "about into over under per via".split()
)


def tokenize(text: str) -> list[str]:
    """Lower-case word tokens for keyword search.

    Keeps compound tokens such as "9,09,360" or "e-mail" *and* their parts, drops stopwords,
    and ignores case and punctuation.
    """
    tokens: list[str] = []
    for match in _TOKEN.finditer((text or "").casefold()):
        token = match.group(0)
        pieces = _PART.findall(token)
        if len(pieces) > 1:
            tokens.append(token)
        tokens.extend(piece for piece in pieces if piece not in STOPWORDS)
    return tokens


def _word_count(text: str) -> int:
    return len(text.split())


def _paragraphs(text: str) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(paragraphs) <= 2:  # dense text (resumes, PDFs): fall back to single newlines
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        if len(lines) > len(paragraphs):
            paragraphs = lines
    return paragraphs


def _split_long(unit: str, max_words: int) -> list[str]:
    """Split an over-long paragraph by sentence, and an over-long sentence by words."""
    if _word_count(unit) <= max_words:
        return [unit]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_SPLIT.split(unit):
        sentence = sentence.strip()
        if not sentence:
            continue
        if _word_count(sentence) > max_words:
            if current:
                pieces.append(current)
                current = ""
            words = sentence.split()
            pieces.extend(" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words))
            continue
        candidate = f"{current} {sentence}".strip()
        if current and _word_count(candidate) > max_words:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def chunk_text(
    text: str,
    max_words: int = MAX_WORDS,
    min_words: int = MIN_WORDS,
    overlap_words: int = OVERLAP_WORDS,
) -> list[str]:
    """Split text into overlapping, paragraph-aware chunks. Never loses content."""
    if not text or not text.strip():
        return []

    units: list[str] = []
    for paragraph in _paragraphs(text):
        units.extend(_split_long(paragraph, max_words))

    chunks: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current}\n{unit}".strip() if current else unit
        if current and _word_count(candidate) > max_words and _word_count(current) >= min_words:
            chunks.append(current)
            tail = " ".join(current.split()[-overlap_words:]) if overlap_words else ""
            current = f"{tail}\n{unit}".strip() if tail else unit
        else:
            current = candidate
    if current:
        # A tiny trailing piece is appended to the previous chunk instead of being dropped.
        if chunks and _word_count(current) < min_words:
            chunks[-1] = f"{chunks[-1]}\n{current}"
        else:
            chunks.append(current)
    return chunks


def sample_text(text: str, limit: int) -> str:
    """Fit long text into `limit` characters by keeping its start, middle and end.

    Unlike a plain text[:limit], this still lets the model see the whole document's shape.
    """
    text = text or ""
    if len(text) <= limit:
        return text
    marker = "\n[...]\n"
    part = max(200, (limit - 2 * len(marker)) // 3)
    middle_start = max(part, len(text) // 2 - part // 2)
    return (
        text[:part].rstrip() + marker
        + text[middle_start:middle_start + part].strip() + marker
        + text[-part:].lstrip()
    )
