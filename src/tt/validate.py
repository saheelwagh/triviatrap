"""Checks every card must pass before it is saved. No model is involved here.

1. The quote appears in the source (after normalising whitespace, case, quotes, and dashes; narrow fuzzy fallback).
2. Every number and capitalised name in the fact also appears in the quote.
3. The fact is a statement, not a question (the question ban).
"""

import re
import unicodedata

from rapidfuzz import fuzz

_QUOTES = {ord(c): "'" for c in "\u2018\u2019\u201a\u201b\u2032\u00b4`"} | {ord(c): '"' for c in "\u201c\u201d\u201e\u201f\u2033"}
_DASHES = re.compile(r"[\u2010-\u2015\u2212\u2e3a\u2e3b]")
FUZZY_THRESHOLD = 95  # high on purpose: this only forgives line-break hyphens and stray characters
MIN_QUOTE_WORDS = 4


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    t = t.translate(_QUOTES).replace("\u00ad", "")
    t = _DASHES.sub("-", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip().lower()


def _strip_edges(t: str) -> str:
    return t.strip(" .,;:!\"'()[]…")


_SENT_SPLIT = re.compile(
    r"(?<!\b[A-Z]\.)(?<!\b(?:Mr|Dr|St|Mt|Jr|Sr|No|vs)\.)(?<=[.!?\]])\s+(?=[\"“'(\[]?[A-Z0-9])"
)


def sentences(paragraphs: list[str]) -> list[str]:
    """Split paragraphs into sentences without breaking initials (G. P. W. Meredith) or Mr./Dr./St."""
    out = []
    for para in paragraphs:
        out.extend(s.strip() for s in _SENT_SPLIT.split(para) if s.strip())
    return out


def extend_quote(fact: str, quote: str, sents: list[str], source_norm: str,
                 context_norm: str | None = None, max_chars: int = 500) -> str | None:
    """If a quote is a fragment, return the shortest run of whole source sentences around it (at most one more on
    each side) that contains every number and name in the fact. The result is still verbatim source text."""
    qn = _strip_edges(normalize(quote))
    sents_norm = [normalize(s) for s in sents]
    loc = None
    for size in (1, 2, 3):
        for i in range(len(sents) - size + 1):
            if qn and qn in " ".join(sents_norm[i:i + size]):
                loc = (i, i + size - 1)
                break
        if loc:
            break
    if not loc:
        return None
    best = None
    for before in range(2):
        for after in range(2):
            s, e = loc[0] - before, loc[1] + after
            if s < 0 or e >= len(sents):
                continue
            window = " ".join(sents[s:e + 1])
            if len(window) <= max_chars and not missing_numbers_and_names(fact, window, source_norm, context_norm):
                if best is None or len(window) < len(best):
                    best = window
    return best


def find_quote(quote: str, source_norm: str) -> tuple[str, int] | None:
    """Return (method, char offset in the normalised source) or None."""
    q = _strip_edges(normalize(quote))
    if len(q.split()) < MIN_QUOTE_WORDS:
        return None
    i = source_norm.find(q)
    if i >= 0:
        return ("exact", i)
    if len(q) >= 25:
        al = fuzz.partial_ratio_alignment(q, source_norm, score_cutoff=FUZZY_THRESHOLD)
        if al is not None:
            return ("fuzzy", al.dest_start)
    return None


_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(text or "")}


# Common capitalised words that are not names (sentence starters, pronouns, months are names and stay in).
_NOT_NAMES = set(
    "a an the in on at of to for from by with and or but if as it its this that these those there here he she "
    "they we you i his her their our your my who what which when where why how while after before during about "
    "around over under only some many most one two three four five six seven eight nine ten first last "
    "also although because since until though yet so then today now".split()
)
_CAP = re.compile(r"\b[A-Z][\w'’\-]*")


def names(text: str) -> set[str]:
    out = set()
    for tok in _CAP.findall(text or ""):
        tok = re.sub(r"['’]s$", "", tok)
        if tok.lower() in _NOT_NAMES or len(tok) < 2:
            continue
        out.add(tok.lower())
    return out


def _sentence_initial(text: str, pos: int) -> bool:
    before = text[:pos].rstrip()
    return not before or before[-1] in ".!?:;\"“(["


def missing_numbers_and_names(fact: str, quote: str, source_norm: str | None = None,
                              context_norm: str | None = None) -> list[str]:
    """Numbers and capitalised names in the fact that the quote does not contain.

    A capitalised word that only starts a sentence ("Soldiers tried...") may be an ordinary word, so it passes
    if it appears anywhere in the source. A name in the middle of a sentence must be in the quote itself, or in
    `context_norm` (an article's title, which is the subject of every quote in it).
    """
    qn = normalize(quote)
    cn = context_norm or ""
    q_numbers = numbers(quote) | numbers(cn)
    missing = [n for n in sorted(numbers(fact)) if n not in q_numbers]
    q_words = set(re.findall(r"[\w'\-]+", qn)) | set(re.findall(r"[\w'\-]+", cn))
    s_words = set(re.findall(r"[\w'\-]+", source_norm)) if source_norm else set()
    seen = set()
    for m in _CAP.finditer(fact or ""):
        tok = re.sub(r"['’]s$", "", m.group(0))
        n = normalize(tok)
        if n in seen or n in _NOT_NAMES or len(tok) < 2:
            continue
        seen.add(n)
        if n in q_words or n in qn:
            continue
        if _sentence_initial(fact, m.start()) and n in s_words:
            continue
        missing.append(n)
    return missing


_QUESTION_START = re.compile(
    r"^\s*(?:(?:who|what|which|whose|whom|why|how|where|when)\s+(?:is|are|was|were|did|does|do|has|have|had|can|could|would|will|should|might)\b"
    r"|name\b|identify\b|guess\b|tell me\b|can you\b|could you\b|do you\b|did you know\b|true or false\b|fill in\b|q\s*[:.]|question\s*[:.])",
    re.IGNORECASE,
)


def is_question(fact: str) -> bool:
    f = (fact or "").strip()
    return "?" in f or bool(_QUESTION_START.match(f)) or "____" in f


def check_card(fact: str, quote: str, source_norm: str,
               context_norm: str | None = None) -> tuple[list[str], tuple[str, int] | None]:
    """Return (reasons to drop, quote location). An empty reason list means the card passes."""
    reasons = []
    fact = (fact or "").strip()
    quote = (quote or "").strip()
    if not fact:
        reasons.append("empty fact")
    if is_question(fact):
        reasons.append("fact is phrased as a question")
    loc = find_quote(quote, source_norm) if quote else None
    if loc is None:
        reasons.append("quote not found in source")
    missing = missing_numbers_and_names(fact, quote, source_norm, context_norm)
    if missing:
        reasons.append("not in quote: " + ", ".join(missing))
    return reasons, loc


STALE_WORDS = re.compile(
    r"\b(record|records|current|currently|tallest|largest|biggest|longest|highest|fastest|oldest|youngest|smallest|"
    r"deepest|richest|first|latest|newest|world's|as of|still holds|to date)\b",
    re.IGNORECASE,
)


def stale_flags(fact: str, this_year: int) -> list[str]:
    flags = []
    if STALE_WORDS.search(fact or ""):
        flags.append("stale-prone")
    years = [int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", fact or "")]
    if any(this_year - 3 <= y <= this_year + 1 for y in years):
        flags.append("recent-year")
    return flags
