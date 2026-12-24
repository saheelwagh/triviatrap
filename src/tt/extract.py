"""Extraction: chunk the source, ask the model for facts with quotes, validate every card in code, dedupe, save."""

import datetime
import json
import re

from pydantic import BaseModel, Field, ValidationError, field_validator

from . import chunk, config, db, dedupe, llm, validate

SIGNALS = ["surprising_number", "record", "origin", "name_link", "visual_potential", "local_connection", "myth_suspect"]
AREAS = ["science", "history", "sport", "film", "music", "literature", "art", "geography", "food", "politics",
         "business", "technology", "nature", "language", "religion", "india", "goa", "general"]

# No question field exists anywhere in this schema.
SCHEMA = {
    "type": "object",
    "properties": {
        "cards": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "fact": {"type": "string"},
                    "quote": {"type": "string"},
                    "signals": {"type": "array", "items": {"type": "string", "enum": SIGNALS}},
                    "area": {"type": "string", "enum": AREAS},
                },
                "required": ["fact", "quote", "signals", "area"],
                "additionalProperties": False,
            },
            "maxItems": 8,  # the grammar stops small models from looping on the array
        }
    },
    "required": ["cards"],
    "additionalProperties": False,
}
SCHEMA["properties"]["cards"]["items"]["properties"]["fact"].update(minLength=15, maxLength=240)
SCHEMA["properties"]["cards"]["items"]["properties"]["quote"].update(minLength=25, maxLength=600)

SYSTEM = f"""You extract trivia facts for a quizmaster from the TEXT you are given.

For every interesting, specific fact in the TEXT, return one card:
- fact: one short declarative sentence stating the fact in plain words. Use only information in the TEXT.
- quote: the exact text from the TEXT that proves the fact, copied character for character: one sentence, or up
  to three consecutive sentences when needed so it contains every name, place, date, and number in the fact.
- signals: zero or more of {", ".join(SIGNALS)}.
- area: one of {", ".join(AREAS)}.

Rules:
- Pick the quote first, then write the fact using only what that quote says.
- Every number, name, place, and year in the fact must appear in the quote. Do not add a country, title,
  or date from elsewhere in the TEXT.
- Never write quiz questions, riddles, or prompts. Never use a question mark. State facts only.
- Do not add outside knowledge. If the TEXT has no usable trivia, return an empty list.
- Prefer surprising numbers, records, origins of names and things, unexpected links between people or places,
  and anything that could be shown as a picture. Mark claims the TEXT itself calls a myth or disputes as myth_suspect.
- Return at most 6 cards, the most surprising first. Never repeat a fact."""


class Card(BaseModel):
    fact: str
    quote: str
    signals: list[str] = Field(default_factory=list)
    area: str = "general"

    @field_validator("signals")
    @classmethod
    def known_signals(cls, v):
        return [s for s in v if s in SIGNALS]


class Cards(BaseModel):
    cards: list[Card]


_SIGNAL_RULES = {
    # a count or amount (57,034 or 986 or 40%), not a bare year
    "surprising_number": re.compile(r"\b\d{1,3}(?:,\d{3})+\b|\b(?!1[0-9]{3}\b|20[0-9]{2}\b)\d{3,}\b|\d+(?:\.\d+)?\s?%"),
    "record": re.compile(r"\b(record|largest|biggest|longest|tallest|highest|fastest|oldest|smallest|deepest)\b", re.I),
    "origin": re.compile(r"\b(named after|name comes|derives? from|origin|originally|coined|invented|founded)\b", re.I),
    "myth_suspect": re.compile(r"\b(myth|legend|apocryphal|disputed|no evidence|misconception|urban legend|hoax)\b", re.I),
}


_ODD_SPACES = re.compile(r"[\u00a0\u2007\u2009\u200a\u202f\u205f\u3000]")


def tidy(text: str) -> str:
    """Some models write narrow no-break spaces and non-breaking hyphens. Store plain ones."""
    return re.sub(r"[ \t]+", " ", _ODD_SPACES.sub(" ", text or "").replace("\u2011", "-")).strip()


def heuristic_signals(fact: str, quote: str) -> set[str]:
    """Cheap keyword signals so small models that leave `signals` empty still get tagged."""
    text = f"{fact} {quote}"
    return {name for name, rx in _SIGNAL_RULES.items() if rx.search(text)}


def _locator(paragraphs_norm: list[str], quote: str, offset: int, total: int) -> str:
    for i, p in enumerate(paragraphs_norm, start=1):
        if validate.find_quote(quote, p):
            return f"para {i}"
    return f"~{round(100 * offset / max(total, 1))}% in"


def extract_resource(resource_id: int, model: str | None = None) -> dict:
    con = db.connect()
    res = con.execute("SELECT * FROM resources WHERE id = ?", (resource_id,)).fetchone()
    if not res:
        return {"ok": False, "error": f"no resource #{resource_id}"}
    text = open(res["source_text_path"], encoding="utf-8").read()
    source_norm = validate.normalize(text)
    paras = chunk.paragraphs(text)
    paragraphs_norm = [validate.normalize(p) for p in paras]
    sents = validate.sentences(paras)
    # An article's title is the subject of every quote in it ("Emu War"), so its words count as present.
    context_norm = validate.normalize(res["title"]) if res["kind"] == "article" and res["title"] else None
    chunks = chunk.chunk_text(text, config.chunk_tokens(), config.overlap_tokens())
    this_year = datetime.date.today().year
    stats = {"chunks": len(chunks), "chunks_skipped": 0, "proposed": 0, "saved": 0, "dropped": 0,
             "duplicates_flagged": 0, "seconds": 0.0, "prompt_tokens": 0, "output_tokens": 0,
             "model": model or config.model(), "provider": config.provider()}
    seen_quotes: set[str] = set()
    for ch in chunks:
        parsed, last_error = None, None
        for _attempt in range(2):  # schema mismatch: retry once, then skip the chunk
            try:
                raw, timing = llm.chat_json(SYSTEM, f"TEXT:\n{ch}", SCHEMA, model)
                stats["seconds"] += timing["seconds"]
                stats["prompt_tokens"] += timing.get("prompt_tokens") or 0
                stats["output_tokens"] += timing.get("output_tokens") or 0
                parsed = Cards.model_validate(raw)
                break
            except llm.TruncatedOutput as e:  # same result on retry at temperature 0
                last_error = str(e)
                break
            except (ValidationError, json.JSONDecodeError, KeyError, TypeError) as e:
                last_error = f"{type(e).__name__}: {e}"[:200]
        if parsed is None:
            stats["chunks_skipped"] += 1
            stats.setdefault("skip_reasons", []).append(last_error)
            continue
        for c in parsed.cards:
            stats["proposed"] += 1
            c.fact = tidy(c.fact)
            quote = tidy(c.quote)
            reasons, loc = validate.check_card(c.fact, quote, source_norm, context_norm)
            extended = False
            if reasons and loc and all(r.startswith("not in quote") for r in reasons):
                longer = validate.extend_quote(c.fact, quote, sents, source_norm, context_norm)
                if longer:
                    reasons2, loc2 = validate.check_card(c.fact, longer, source_norm, context_norm)
                    if not reasons2:
                        reasons, loc, quote, extended = reasons2, loc2, longer, True
            qkey = validate.normalize(quote)
            if not reasons and qkey in seen_quotes:
                reasons = ["same quote already used in this resource (chunk overlap)"]
            if reasons:
                stats["dropped"] += 1
                con.execute(
                    "INSERT INTO dropped (resource_id, fact, quote, reasons, created_at) VALUES (?,?,?,?,?)",
                    (resource_id, c.fact, c.quote, json.dumps(reasons), db.now()),
                )
                continue
            seen_quotes.add(qkey)
            signals = sorted(set(c.signals) | heuristic_signals(c.fact, quote))
            flags = validate.stale_flags(c.fact, this_year)
            if loc[0] == "fuzzy":
                flags.append("quote-fuzzy-match")
            if extended:
                flags.append("quote-extended")
                stats["quotes_extended"] = stats.get("quotes_extended", 0) + 1
            dup = dedupe.find_duplicate(con, c.fact, quote)
            if dup:
                flags.append(f"possible duplicate of #{dup}")
                stats["duplicates_flagged"] += 1
            con.execute(
                """INSERT INTO cards (resource_id, fact, quote, locator, signals, flags, suggested_area, area, project,
                   status, dup_of, created_at) VALUES (?,?,?,?,?,?,?,?,?, 'pending', ?, ?)""",
                (resource_id, c.fact.strip(), quote, _locator(paragraphs_norm, quote, loc[1], len(source_norm)),
                 json.dumps(signals), json.dumps(flags), c.area, None, res["project"], dup, db.now()),
            )
            stats["saved"] += 1
        con.commit()
    stats["seconds"] = round(stats["seconds"], 1)
    con.execute("UPDATE resources SET status = 'done', stats = ?, error = NULL WHERE id = ?", (json.dumps(stats), resource_id))
    con.commit()
    return {"ok": True, "resource_id": resource_id, **stats}
