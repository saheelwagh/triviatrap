"""Express: retrieve cards with filters. Returns cards only; the quizmaster writes the questions."""

import csv
import io
import json

from . import db


def search(status=None, area=None, signal=None, project=None, unused_at=None, text=None, limit=50) -> dict:
    con = db.connect()
    sql = "SELECT c.*, r.url, r.title FROM cards c JOIN resources r ON r.id = c.resource_id WHERE 1=1"
    args: list = []
    statuses = [s.strip() for s in (status or "kept,starred").split(",") if s.strip()]
    sql += f" AND c.status IN ({','.join('?' * len(statuses))})"
    args += statuses
    if area:
        sql += " AND lower(COALESCE(c.area, c.suggested_area)) = lower(?)"
        args.append(area)
    if project:
        sql += " AND lower(c.project) LIKE lower(?)"
        args.append(f"%{project}%")
    if text:
        sql += " AND (lower(c.fact) LIKE lower(?) OR lower(c.quote) LIKE lower(?) OR lower(COALESCE(c.note,'')) LIKE lower(?))"
        args += [f"%{text}%"] * 3
    if unused_at:
        sql += " AND c.id NOT IN (SELECT card_id FROM usage WHERE lower(event) = lower(?))"
        args.append(unused_at)
    sql += " ORDER BY CASE c.status WHEN 'starred' THEN 0 ELSE 1 END, c.id DESC"
    rows = [db.card_dict(r) for r in con.execute(sql, args)]
    if signal:
        rows = [r for r in rows if signal in r["signals"]]
    rows = rows[:limit]
    lines = [f"{len(rows)} card{'s' if len(rows) != 1 else ''} (source-quoted, not independently verified):"]
    for r in rows:
        star = "★ " if r["status"] == "starred" else ""
        where = " · ".join(x for x in [r.get("project"), r.get("area") or r.get("suggested_area")] if x)
        lines.append(f"[{r['id']}] {star}{r['fact']}  ({where})")
    return {"ok": True, "count": len(rows), "cards": rows, "text": "\n".join(lines)}


def stats() -> dict:
    con = db.connect()
    cards = [db.card_dict(r) for r in con.execute("SELECT * FROM cards")]
    by_status = {}
    by_signal: dict[str, dict] = {}
    by_area: dict[str, dict] = {}
    for c in cards:
        by_status[c["status"]] = by_status.get(c["status"], 0) + 1
        bucket = {"kept": "kept", "starred": "kept", "archived": "kept", "discarded": "discarded"}.get(c["status"], "pending")
        for s in c["signals"] or ["(none)"]:
            by_signal.setdefault(s, {"kept": 0, "discarded": 0, "pending": 0})[bucket] += 1
        a = c.get("area") or c.get("suggested_area") or "general"
        by_area.setdefault(a, {"kept": 0, "discarded": 0, "pending": 0})[bucket] += 1
    dropped = {}
    for r in con.execute("SELECT reasons FROM dropped"):
        for reason in json.loads(r["reasons"]):
            key = reason.split(":")[0]
            dropped[key] = dropped.get(key, 0) + 1
    res = {r["status"]: r["n"] for r in con.execute("SELECT status, COUNT(*) AS n FROM resources GROUP BY status")}
    return {"ok": True, "resources": res, "cards": by_status, "by_signal": by_signal, "by_area": by_area,
            "dropped_by_validator": dropped}


def export_csv(path: str | None = None) -> dict:
    con = db.connect()
    rows = con.execute(
        "SELECT c.id, c.status, c.fact, c.quote, c.locator, c.signals, c.flags, COALESCE(c.area, c.suggested_area) AS area, "
        "c.project, c.note, c.dup_of, r.url, r.title, c.created_at, c.reviewed_at FROM cards c "
        "JOIN resources r ON r.id = c.resource_id ORDER BY c.id"
    ).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(rows[0].keys() if rows else ["id"])
    for r in rows:
        w.writerow(list(r))
    if path:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(buf.getvalue())
        return {"ok": True, "path": path, "rows": len(rows)}
    return {"ok": True, "rows": len(rows), "csv": buf.getvalue()}
