"""Record review decisions. keep and star file the card by project (from the capture hint) and area."""

import re

from . import db

ACTIONS = {"k": "keep", "s": "star", "d": "discard", "n": "note", "u": "used"}
_TOKEN = re.compile(r"(\d+(?:\s*,\s*\d+)*)\s*([ksdnu])(?![a-z])", re.IGNORECASE)


def parse_batch(text: str) -> list[tuple[int, str, str | None]]:
    """'3k 5s 7d 9n needs a visual 4,6k' -> [(3,'keep',None), (5,'star',None), (7,'discard',None), (9,'note','needs a visual'), ...]"""
    text = text or ""
    matches = list(_TOKEN.finditer(text))
    out = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        extra = text[m.end():end].strip(" ,;.") or None
        action = ACTIONS[m.group(2).lower()]
        for num in re.findall(r"\d+", m.group(1)):
            out.append((int(num), action, extra if action in ("note", "used") else None))
    return out


def apply(card_id: int, action: str, text: str | None = None, area: str | None = None, project: str | None = None) -> dict:
    con = db.connect()
    card = con.execute(
        "SELECT c.*, r.project AS resource_project FROM cards c JOIN resources r ON r.id = c.resource_id WHERE c.id = ?",
        (card_id,),
    ).fetchone()
    if not card:
        return {"ok": False, "card_id": card_id, "error": "no such card"}
    filed_project = project or card["project"] or card["resource_project"]
    filed_area = area or card["area"] or card["suggested_area"] or "general"
    status, note = card["status"], card["note"]
    if action == "keep":
        status = "kept"
    elif action == "star":
        status = "starred"
    elif action == "discard":
        status = "discarded"
    elif action == "note":
        note = text or note
        if status in ("pending", "discarded"):
            status = "kept"
    elif action == "used":
        if not text:
            return {"ok": False, "card_id": card_id, "error": "used needs an event name"}
        con.execute("INSERT OR IGNORE INTO usage (card_id, event, date) VALUES (?, ?, ?)", (card_id, text, db.now()[:10]))
        con.execute("INSERT OR IGNORE INTO projects (name) VALUES (?)", (text,))
        status = "archived"
    elif action == "archive":
        status = "archived"
    else:
        return {"ok": False, "card_id": card_id, "error": f"unknown action {action}"}
    if filed_project:
        con.execute("INSERT OR IGNORE INTO projects (name) VALUES (?)", (filed_project,))
    con.execute(
        "UPDATE cards SET status = ?, note = ?, area = ?, project = ?, reviewed_at = ? WHERE id = ?",
        (status, note, filed_area if status != "discarded" else card["area"], filed_project, db.now(), card_id),
    )
    con.commit()
    where = " · ".join(x for x in [filed_project, filed_area] if x)
    if action == "used":
        message = f"Card {card_id} marked used at {text} and archived."
    elif action == "note":
        message = f"Card {card_id} kept with a note ({where})."
    else:
        message = {"kept": f"Card {card_id} kept ({where}).", "starred": f"Card {card_id} starred ({where}).",
                   "discarded": f"Card {card_id} discarded.", "archived": f"Card {card_id} archived."}[status]
    return {"ok": True, "card_id": card_id, "action": action, "status": status, "area": filed_area,
            "project": filed_project, "note": note, "message": message}


def apply_batch(text: str) -> dict:
    decisions = parse_batch(text)
    if not decisions:
        return {"ok": False, "error": "no decisions found; use the form 3k 5s 7d 9n note text"}
    results = [apply(cid, action, extra) for cid, action, extra in decisions]
    con = db.connect()
    pending = con.execute("SELECT COUNT(*) FROM cards WHERE status = 'pending'").fetchone()[0]
    done = [r for r in results if r["ok"]]
    counts = {}
    for r in done:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    summary = ", ".join(f"{v} {k}" for k, v in counts.items()) or "nothing changed"
    errors = [f"#{r['card_id']}: {r['error']}" for r in results if not r["ok"]]
    return {"ok": True, "results": results, "pending_left": pending,
            "message": f"Recorded: {summary}. {pending} card{'s' if pending != 1 else ''} still pending."
            + (f" Problems: {'; '.join(errors)}" if errors else "")}
