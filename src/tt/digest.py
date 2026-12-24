"""End-of-day digest: pending cards grouped by resource. Unreviewed cards carry over to the next digest."""

import datetime
from urllib.parse import urlparse

from . import config, db

LABEL = "source-quoted, not independently verified"


def build(since: str | None = None, max_cards: int | None = None) -> dict:
    con = db.connect()
    max_cards = max_cards or config.digest_max_cards()
    sql = "SELECT * FROM cards WHERE status = 'pending'"
    args: list = []
    if since:
        sql += " AND created_at >= ?"
        args.append(since)
    cards = [db.card_dict(r) for r in con.execute(sql + " ORDER BY resource_id, id", args)]
    shown, held = cards[:max_cards], cards[max_cards:]
    resources = {r["id"]: db.resource_dict(r) for r in con.execute("SELECT * FROM resources")}
    groups = []
    for c in shown:
        if not groups or groups[-1]["resource_id"] != c["resource_id"]:
            res = resources.get(c["resource_id"], {})
            groups.append({"resource_id": c["resource_id"], "title": res.get("title"), "url": res.get("url"),
                           "project": res.get("project"), "hint": res.get("hint"), "cards": []})
        groups[-1]["cards"].append(c)
    working = [r for r in resources.values() if r["status"] in ("queued", "extracting")]
    failed = [r for r in resources.values() if r["status"] == "failed" and not r.get("stats")]
    return {
        "ok": True,
        "label": LABEL,
        "pending_total": len(cards),
        "shown": len(shown),
        "carried_over": len(held),
        "groups": groups,
        "still_extracting": [{"id": r["id"], "url": r["url"], "title": r["title"]} for r in working],
        "failed": [{"id": r["id"], "url": r["url"], "error": r["error"]} for r in failed],
        "text": render(groups, len(cards), len(held), working, failed),
    }


def _source_name(g: dict) -> str:
    if g.get("url"):
        host = urlparse(g["url"]).netloc.removeprefix("www.")
        return f"{g.get('title') or host} ({host})"
    return f"pasted text: {g.get('title') or ''}".strip()


def render(groups, total, held, working, failed) -> str:
    day = datetime.datetime.now().astimezone().strftime("%a %d %b")
    n_res = len(groups)
    if not total:
        lines = [f"TriviaTrap digest, {day}: nothing to review."]
    else:
        lines = [f"TriviaTrap digest, {day}: {total - held} card{'s' if total - held != 1 else ''} from {n_res} "
                 f"resource{'s' if n_res != 1 else ''} ({LABEL})."]
    for g in groups:
        head = f"\n#{g['resource_id']} {_source_name(g)}"
        if g.get("project"):
            head += f" · project: {g['project']}"
        lines.append(head)
        for c in g["cards"]:
            lines.append(f"[{c['id']}] {c['fact']}")
            lines.append(f"   “{c['quote']}” ({c['locator']})")
            meta = [*c["signals"], c.get("suggested_area") or ""]
            meta = [m for m in meta if m]
            if c["flags"]:
                meta.append("⚑ " + ", ".join(c["flags"]))
            if meta:
                lines.append("   " + " · ".join(meta))
    if held:
        lines.append(f"\n{held} more card{'s' if held != 1 else ''} will carry over to the next digest.")
    if working:
        lines.append("Still extracting: " + ", ".join(f"#{r['id']}" for r in working))
    if failed:
        lines.append("Could not read: " + ", ".join(f"#{r['id']} ({(r['error'] or '')[:60]})" for r in failed))
    if total:
        lines.append("\nReply with card numbers and letters, e.g. 14k 15s 16d 17n needs a visual")
        lines.append("k keep · s star · d discard · n keep with a note")
    return "\n".join(lines)
