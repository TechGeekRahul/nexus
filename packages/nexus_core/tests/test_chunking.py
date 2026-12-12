"""Document chunking."""

import pytest

from nexus_core.ingestion.chunking import chunk_document


def test_an_empty_document_has_no_chunks() -> None:
    assert chunk_document(None, None) == []
    assert chunk_document("  ", "  ") == []


def test_a_short_document_is_one_chunk_with_its_title() -> None:
    assert chunk_document("Retry budget", "Cap retries at three.") == [
        "Retry budget\n\nCap retries at three."
    ]
    assert chunk_document(None, "Cap retries at three.") == ["Cap retries at three."]


def test_long_text_overlaps_and_always_advances() -> None:
    text = "abcdefghijklmnopqrst"
    chunks = chunk_document(None, text, size=10, overlap=4)
    assert chunks == ["abcdefghij", "ghijklmnop", "mnopqrst"]
    assert chunk_document("Title", text, size=10, overlap=4)[0].startswith("Title\n\n")


def test_a_paragraph_break_is_preferred() -> None:
    body = ("A" * 1000) + "\n\n" + ("B" * 400)
    chunks = chunk_document(None, body, size=1200, overlap=0)
    assert chunks[0] == "A" * 1000
    assert "B" in chunks[1]


def test_invalid_sizes_are_rejected() -> None:
    with pytest.raises(ValueError, match="overlap"):
        chunk_document("Title", "body", size=10, overlap=10)
