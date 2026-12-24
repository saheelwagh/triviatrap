"""Split source text into overlapping chunks on paragraph boundaries. Tokens are estimated at 4 characters each."""

import re


def paragraphs(text: str) -> list[str]:
    """Article extractors put one paragraph per line; pasted text may use blank lines. Both count."""
    return [p.strip() for p in re.split(r"\n+", text or "") if p.strip()]


def chunk_text(text: str, max_tokens: int = 1500, overlap_tokens: int = 200) -> list[str]:
    max_chars = max(400, max_tokens * 4)
    overlap = max(0, min(overlap_tokens * 4, max_chars // 3))
    paras = paragraphs(text)
    chunks: list[str] = []
    cur = ""
    for p in paras:
        while len(p) > max_chars:  # one very long paragraph: hard split with overlap
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:max_chars])
            p = p[max_chars - overlap:]
        if not cur:
            cur = p
        elif len(cur) + 2 + len(p) <= max_chars:
            cur = cur + "\n\n" + p
        else:
            chunks.append(cur)
            tail = cur[-overlap:] if overlap else ""
            cur = (tail + "\n\n" + p) if tail else p
    if cur:
        chunks.append(cur)
    return chunks


def paragraph_of(source_norm_offsets: list[int], offset: int) -> int:
    """1-based paragraph number for a character offset, given paragraph start offsets."""
    n = 1
    for i, start in enumerate(source_norm_offsets, start=1):
        if start <= offset:
            n = i
        else:
            break
    return n
