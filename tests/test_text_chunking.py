"""Unit tests for splitting knowledge articles into chunks."""

import pytest

from services.api_service.knowledge.chunking import split_into_chunks


def test_empty_text_gives_no_chunks():
    assert split_into_chunks("   \n\n  ") == []


def test_short_text_is_one_chunk():
    assert split_into_chunks("Refunds take 5 days.") == ["Refunds take 5 days."]


def test_small_paragraphs_are_glued_together():
    chunks = split_into_chunks("First paragraph.\n\nSecond paragraph.", max_chars=100)
    assert chunks == ["First paragraph.\n\nSecond paragraph."]


def test_paragraphs_are_split_when_they_do_not_fit():
    first = "a" * 60
    second = "b" * 60
    assert split_into_chunks(f"{first}\n\n{second}", max_chars=100) == [first, second]


def test_long_paragraph_is_cut_at_word_boundaries():
    words = " ".join(["word"] * 300)  # 1499 characters
    chunks = split_into_chunks(words, max_chars=500)
    assert len(chunks) == 3
    for chunk in chunks:
        assert len(chunk) <= 500
        assert not chunk.startswith(" ") and not chunk.endswith(" ")
    assert " ".join(chunks).split(" ") == ["word"] * 300


def test_a_single_huge_word_is_cut_hard():
    chunks = split_into_chunks("x" * 1200, max_chars=500)
    assert [len(chunk) for chunk in chunks] == [500, 500, 200]


def test_every_chunk_respects_the_limit_and_no_text_is_lost():
    text = "\n\n".join(f"Paragraph {number} " + "lorem ipsum " * number for number in range(1, 40))
    chunks = split_into_chunks(text, max_chars=500)
    assert all(len(chunk) <= 500 for chunk in chunks)
    assert "".join(chunks).replace("\n", "").replace(" ", "") == text.replace("\n", "").replace(" ", "")


def test_invalid_limit_is_rejected():
    with pytest.raises(ValueError):
        split_into_chunks("text", max_chars=0)
