"""Split a document into the texts that get embedded."""

CHUNK_SIZE = 1200
CHUNK_OVERLAP = 200
_SEPARATORS = ("\n\n", "\n", ". ", " ")


def chunk_document(
    title: str | None,
    body: str | None,
    *,
    size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    """Return chunk texts. Each chunk carries the title when the document has one."""
    if size < 1 or overlap < 0 or overlap >= size:
        raise ValueError("chunk size must be larger than the overlap")
    heading = title.strip() if title else ""
    source = body.strip() if body else ""
    if not source and not heading:
        return []
    if not source:
        return [heading]
    parts = _split(source, size, overlap)
    if not heading:
        return parts
    return [f"{heading}\n\n{part}" for part in parts]


def _split(text: str, size: int, overlap: int) -> list[str]:
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            end = _break_before(text, start, end)
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def _break_before(text: str, start: int, end: int) -> int:
    window = text[start:end]
    for separator in _SEPARATORS:
        index = window.rfind(separator)
        if index > 0:
            return start + index + len(separator)
    return end
