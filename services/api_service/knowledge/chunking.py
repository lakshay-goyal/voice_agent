"""
Split a long article into small pieces ("chunks") before embedding it.

Why: one embedding for a whole 5-page document is too blurry - the caller's
question usually matches ONE paragraph. Small chunks (~500 characters) also
keep the text the agent reads out loud short.

Rules (simple on purpose):
  1. Split the text into paragraphs (blank lines).
  2. Glue neighbouring paragraphs together while they still fit in `max_chars`.
  3. A single paragraph that is too long is cut at word boundaries.
"""

DEFAULT_CHUNK_CHARS = 500


def _split_paragraphs(text: str) -> list[str]:
    paragraphs = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        cleaned = " ".join(block.split())  # collapse newlines / repeated spaces
        if cleaned:
            paragraphs.append(cleaned)
    return paragraphs


def _split_long_paragraph(paragraph: str, max_chars: int) -> list[str]:
    """Cut at spaces. A single word longer than max_chars is cut hard."""
    pieces = []
    current = ""
    for word in paragraph.split(" "):
        while len(word) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(word[:max_chars])
            word = word[max_chars:]
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= max_chars:
            current = current + " " + word
        else:
            pieces.append(current)
            current = word
    if current:
        pieces.append(current)
    return pieces


def split_into_chunks(text: str, max_chars: int = DEFAULT_CHUNK_CHARS) -> list[str]:
    """Return the chunks in reading order. Empty text gives an empty list."""
    if max_chars <= 0:
        raise ValueError("max_chars must be a positive number")

    pieces: list[str] = []
    for paragraph in _split_paragraphs(text):
        if len(paragraph) <= max_chars:
            pieces.append(paragraph)
        else:
            pieces.extend(_split_long_paragraph(paragraph, max_chars))

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if not current:
            current = piece
        elif len(current) + 2 + len(piece) <= max_chars:
            current = current + "\n\n" + piece
        else:
            chunks.append(current)
            current = piece
    if current:
        chunks.append(current)
    return chunks
