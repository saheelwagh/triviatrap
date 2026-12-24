"""A short summary of each source for the digest: what, where, when, why, and connections.

One model call per source, made after extraction. Every point is checked in code the way cards are: a point is
dropped if it names a number or a capitalised name that appears nowhere in the source, or if it is phrased as a
question. Links to your other sources are found in code, from the names that sources share.
"""

import json
import re

from pydantic import BaseModel, Field, ValidationError

from . import db, llm, validate
from .extract import tidy

FIELDS = ("what", "where", "when", "why")
MAX_CHARS = 24000  # about 6,000 tokens of source text

SCHEMA = {
    "type": "object",
    "properties": {
        "what": {"type": "string", "maxLength": 220},
        "where": {"type": "string", "maxLength": 180},
        "when": {"type": "string", "maxLength": 180},
        "why": {"type": "string", "maxLength": 260},
        "connections": {"type": "array", "items": {"type": "string", "maxLength": 220}, "maxItems": 4},
    },
    "required": ["what", "where", "when", "why", "connections"],
    "additionalProperties": False,
}

SYSTEM = """You summarise one source for a quizmaster who skims many sources each evening.

Return five short fields, using only the TEXT:
- what: the main subject or event, in one line of at most 20 words.
- where: the places involved, at most 15 words.
- when: the dates or period, at most 15 words.
- why: the reason, cause, or significance that the TEXT gives, at most 25 words.
- connections: up to 4 links between named people, places, things, or events in the TEXT that could make a good
  quiz link. Write each as "A – B: how they connect", in at most 20 words.

Leave a field as an empty string if the TEXT does not say. Add no outside knowledge. Never write questions."""


class Summary(BaseModel):
    what: str = ""
    where: str = ""
    when: str = ""
    why: str = ""
    connections: list[str] = Field(default_factory=list)


def check_point(point: str, text: str, source_norm: str, context_norm: str | None) -> list[str]:
    reasons = []
    if validate.is_question(point):
        reasons.append("phrased as a question")
    missing = validate.missing_numbers_and_names(point, text, source_norm, context_norm)
    if missing:
        reasons.append("not in source: " + ", ".join(missing))
    return reasons


def summarize_resource(resource_id: int, model: str | None = None) -> dict:
    con = db.connect()
    res = con.execute("SELECT * FROM resources WHERE id = ?", (resource_id,)).fetchone()
    if not res or not res["source_text_path"]:
        return {"ok": False, "resource_id": resource_id, "error": "no saved text for this source"}
    text = open(res["source_text_path"], encoding="utf-8").read()
    source_norm = validate.normalize(text)
    context_norm = validate.normalize(res["title"]) if res["kind"] == "article" and res["title"] else None
    head = f"TITLE: {res['title']}\n" if res["kind"] == "article" and res["title"] else ""
    try:
        raw, stats = llm.chat_json(SYSTEM, f"{head}TEXT:\n{text[:MAX_CHARS]}", SCHEMA, model)
        parsed = Summary.model_validate(raw)
    except (llm.LLMError, ValidationError, json.JSONDecodeError, KeyError, TypeError) as e:
        return {"ok": False, "resource_id": resource_id, "error": f"{type(e).__name__}: {e}"[:300]}
    out: dict = {}
    dropped = []
    for field in FIELDS:
        point = tidy(getattr(parsed, field))
        reasons = check_point(point, text, source_norm, context_norm) if point else []
        if reasons:
            dropped.append({"field": field, "point": point, "reasons": reasons})
            point = ""
        out[field] = point
    out["connections"] = []
    for c in parsed.connections:
        c = tidy(c)
        reasons = check_point(c, text, source_norm, context_norm) if c else ["empty"]
        if reasons:
            dropped.append({"field": "connections", "point": c, "reasons": reasons})
        else:
            out["connections"].append(c)
    out.update(dropped=dropped, model=stats["model"], seconds=stats["seconds"])
    con.execute("UPDATE resources SET summary = ? WHERE id = ?", (json.dumps(out, ensure_ascii=False), resource_id))
    con.commit()
    return {"ok": True, "resource_id": resource_id, **out}


def summarize_missing() -> list[dict]:
    con = db.connect()
    rows = con.execute(
        "SELECT id FROM resources WHERE status = 'done' AND summary IS NULL AND source_text_path IS NOT NULL ORDER BY id"
    ).fetchall()
    return [summarize_resource(r["id"]) for r in rows]


# ---- links between sources, found in code ----

_NAME = re.compile(r"[A-Z][\w’'\-]*(?:\s+(?:of|de|da|del|du|la|le|van|von|al|bin)\s+[A-Z][\w’'\-]*|\s+[A-Z][\w’'\-]*)*")
_SKIP = set(
    "january february march april may june july august september october november december monday tuesday wednesday "
    "thursday friday saturday sunday today wikipedia internet government state city country world war".split()
)


def names_in(text: str) -> dict[str, str]:
    """Proper names in a text, as {normalised: display}. A single capitalised word that starts a sentence is skipped."""
    out: dict[str, str] = {}
    for m in _NAME.finditer(text or ""):
        name = re.sub(r"^(?:The|A|An)\s+", "", m.group(0)).strip(" -’'")
        key = validate.normalize(name)
        if len(key) < 3 or key in validate._NOT_NAMES or key in _SKIP:
            continue
        if " " not in name and validate._sentence_initial(text, m.start()):
            continue
        out.setdefault(key, name)
    return out


def cross_links(con, resources: dict[int, dict], limit: int = 3) -> dict[int, list[dict]]:
    """For each source, names it shares with your other sources: [{name, resource_id, title}]."""
    facts: dict[int, list[str]] = {}
    for r in con.execute("SELECT resource_id, fact FROM cards WHERE status != 'discarded'"):
        facts.setdefault(r["resource_id"], []).append(r["fact"])
    names: dict[int, dict[str, str]] = {}
    for rid, res in resources.items():
        s = res.get("summary") or {}
        parts = [s.get(f, "") for f in FIELDS] + list(s.get("connections", [])) + facts.get(rid, [])
        names[rid] = {}
        for part in parts:
            for k, v in names_in(part).items():
                names[rid].setdefault(k, v)
    links: dict[int, list[dict]] = {}
    for rid, mine in names.items():
        found = []
        for other, theirs in names.items():
            if other == rid:
                continue
            shared = sorted(set(mine) & set(theirs), key=lambda k: (-len(k), k))
            if shared:
                found.append({"name": mine[shared[0]], "resource_id": other,
                              "title": resources[other].get("title") or resources[other].get("url")})
        links[rid] = found[:limit]
    return links
