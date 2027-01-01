import random

from chunking import chunk_text, sample_text, tokenize


def words(text):
    return set(text.split())


def test_short_intro_is_not_dropped():
    intro = " ".join(f"intro{i}" for i in range(30))
    big = " ".join(f"body{i}" for i in range(170))
    text = "\n\n".join([intro, big, big])
    chunks = chunk_text(text)
    assert words(text) <= words(" ".join(chunks))


def test_short_ending_is_not_dropped():
    big = " ".join(f"body{i}" for i in range(170))
    tail = " ".join(f"tail{i}" for i in range(25))
    chunks = chunk_text("\n\n".join([big, big, tail]))
    assert "tail24" in " ".join(chunks)


def test_no_text_is_ever_lost_on_random_documents():
    rng = random.Random(7)
    for _ in range(60):
        paragraphs = []
        for p in range(rng.randint(1, 12)):
            sentences = [" ".join(f"w{p}_{s}_{i}" for i in range(rng.randint(1, 40))) + "." for s in range(rng.randint(1, 6))]
            paragraphs.append(" ".join(sentences))
        text = "\n\n".join(paragraphs)
        chunks = chunk_text(text)
        assert words(text) <= words(" ".join(chunks))
        assert all(c.strip() for c in chunks)


def test_long_paragraph_is_split_and_bounded():
    text = " ".join(f"Sentence number {i} says something useful." for i in range(120))
    chunks = chunk_text(text)
    assert len(chunks) > 3
    assert max(len(c.split()) for c in chunks) <= 150 + 30 + 25   # max + merged tail + overlap


def test_single_giant_word_run_is_split():
    chunks = chunk_text(" ".join(["word"] * 1000))
    assert len(chunks) > 5


def test_consecutive_chunks_overlap():
    text = "\n\n".join(" ".join(f"p{p}w{i}" for i in range(100)) for p in range(4))
    chunks = chunk_text(text)
    assert len(chunks) >= 2
    assert words(chunks[0].split("\n")[-1][-60:]) & words(chunks[1])


def test_tiny_and_empty_inputs():
    assert chunk_text("") == []
    assert chunk_text("   \n\n  ") == []
    assert chunk_text("just a few words") == ["just a few words"]


def test_tokenize_ignores_case_punctuation_and_stopwords():
    assert tokenize("The Salary, per annum!") == ["salary", "annum"]
    tokens = tokenize("Gross: 9,09,360/- and e-mail")
    assert "9,09,360" in tokens and "e-mail" in tokens and "mail" in tokens


def test_sample_text_keeps_start_middle_end():
    text = "START " + "x " * 5000 + "MIDDLE " + "y " * 5000 + "END"
    out = sample_text(text, 1500)
    assert len(out) <= 1700
    assert out.startswith("START") and out.endswith("END") and "[...]" in out
    assert sample_text("short", 1500) == "short"
