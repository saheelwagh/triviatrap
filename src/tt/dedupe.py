"""Near-duplicate facts are flagged with dup_of, never deleted."""

from rapidfuzz import fuzz

from . import validate

FACT_THRESHOLD = 85   # token_set_ratio on the fact
QUOTE_THRESHOLD = 92  # partial_ratio on the quote: two cards proved by the same passage


def find_duplicate(con, fact: str, quote: str = "", exclude_id: int | None = None) -> int | None:
    f = validate.normalize(fact)
    q = validate.normalize(quote)
    best_id, best = None, 0.0
    for r in con.execute("SELECT id, fact, quote FROM cards WHERE status != 'discarded'"):
        if r["id"] == exclude_id:
            continue
        fs = fuzz.token_set_ratio(f, validate.normalize(r["fact"]))
        qs = fuzz.partial_ratio(q, validate.normalize(r["quote"])) if q and len(q) >= 25 else 0
        score = max(fs if fs >= FACT_THRESHOLD else 0, qs if qs >= QUOTE_THRESHOLD else 0)
        if score > best:
            best_id, best = r["id"], score
    return best_id
