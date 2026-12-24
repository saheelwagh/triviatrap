"""End-of-day digest. For each source: a short what / where / when / why / connections summary, then its pending
cards. Unreviewed cards carry over to the next digest.

The desktop page (`tt serve`) shows the same data with review buttons. `tt digest --text` prints a compact version,
and `--full` prints every card with its quote.
"""

import datetime
import subprocess
from urllib.parse import urlparse

from . import config, db, summarize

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
    links = summarize.cross_links(con, resources)
    groups = []
    for c in shown:
        if not groups or groups[-1]["resource_id"] != c["resource_id"]:
            res = resources.get(c["resource_id"], {})
            groups.append({"resource_id": c["resource_id"], "title": res.get("title"), "url": res.get("url"),
                           "kind": res.get("kind"), "project": res.get("project"), "hint": res.get("hint"),
                           "captured_at": res.get("captured_at"), "summary": res.get("summary"),
                           "links": links.get(c["resource_id"], []), "cards": []})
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
        "text": render(groups, len(shown), len(held), working, failed),
        "full_text": render_full(groups, len(shown), len(held), working, failed),
    }


def source_name(g: dict) -> str:
    if g.get("url"):
        host = urlparse(g["url"]).netloc.removeprefix("www.")
        return f"{g.get('title') or host} ({host})"
    return f"pasted text: {g.get('title') or ''}".strip()


def _ranges(ids: list[int]) -> str:
    out, start, prev = [], None, None
    for i in ids + [None]:
        if start is None:
            start = prev = i
        elif i is not None and i == prev + 1:
            prev = i
        else:
            out.append(str(start) if start == prev else f"{start}–{prev}")
            start = prev = i
    return ", ".join(out)


def _head(n_cards: int, n_res: int) -> str:
    day = datetime.datetime.now().astimezone().strftime("%a %d %b")
    if not n_cards:
        return f"TriviaTrap digest, {day}: nothing to review."
    return (f"TriviaTrap digest, {day}: {n_cards} card{'s' if n_cards != 1 else ''} from {n_res} "
            f"source{'s' if n_res != 1 else ''} ({LABEL}).")


def _tail(lines: list[str], held: int, working: list, failed: list) -> None:
    if held:
        lines.append(f"\n{held} more card{'s' if held != 1 else ''} will carry over to the next digest.")
    if working:
        lines.append("Still extracting: " + ", ".join(f"#{r['id']}" for r in working))
    if failed:
        lines.append("Could not read: " + ", ".join(f"#{r['id']} ({(r['error'] or '')[:60]})" for r in failed))


def render(groups, n_cards, held, working, failed) -> str:
    lines = [_head(n_cards, len(groups))]
    for g in groups:
        head = f"\n#{g['resource_id']} {source_name(g)}"
        if g.get("project"):
            head += f" · project: {g['project']}"
        lines.append(head)
        s = g.get("summary") or {}
        if s:
            for f in summarize.FIELDS:
                if s.get(f):
                    lines.append(f"{f.capitalize()}: {s[f]}")
            if s.get("connections"):
                lines.append("Connections:")
                lines += [f"  • {c}" for c in s["connections"]]
        else:
            lines.append("(summary not ready yet)")
        if g["links"]:
            lines.append("In your other sources: " + "; ".join(f"{x['name']} (#{x['resource_id']})" for x in g["links"]))
        ids = [c["id"] for c in g["cards"]]
        lines.append(f"{len(ids)} card{'s' if len(ids) != 1 else ''} to review: {_ranges(ids)}")
    _tail(lines, held, working, failed)
    if n_cards:
        lines.append("\nEvery card with its quote: tt digest --full")
        lines.append("Review with codes in Telegram or `tt review --batch`: 3k 5s 7d 9n needs a visual")
    return "\n".join(lines)


def render_full(groups, n_cards, held, working, failed) -> str:
    lines = [_head(n_cards, len(groups))]
    for g in groups:
        head = f"\n#{g['resource_id']} {source_name(g)}"
        if g.get("project"):
            head += f" · project: {g['project']}"
        lines.append(head)
        for c in g["cards"]:
            lines.append(f"[{c['id']}] {c['fact']}")
            lines.append(f"   “{c['quote']}” ({c['locator']})")
            meta = [m for m in [*c["signals"], c.get("suggested_area") or ""] if m]
            if c["flags"]:
                meta.append("⚑ " + ", ".join(c["flags"]))
            if meta:
                lines.append("   " + " · ".join(meta))
    _tail(lines, held, working, failed)
    if n_cards:
        lines.append("\nReply with card numbers and letters, e.g. 14k 15s 16d 17n needs a visual")
        lines.append("k keep · s star · d discard · n keep with a note")
    return "\n".join(lines)


def notify() -> dict:
    """For the 9 PM automation: finish any missing summaries, then show a desktop notification."""
    summarize.summarize_missing()
    d = build()
    n, r = d["pending_total"], len(d["groups"])
    msg = f"{n} card{'s' if n != 1 else ''} from {r} source{'s' if r != 1 else ''} to review" if n else "Nothing new to review"
    shown = False
    try:  # macOS only; the counts are the only text passed to AppleScript
        subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "TriviaTrap" subtitle "Run: tt digest --text"'],
                       timeout=10, check=False, capture_output=True)
        shown = True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return {"ok": True, "message": f"{msg}. Run: tt digest --text", "notification_shown": shown}
