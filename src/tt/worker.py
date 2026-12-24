"""Background queue: fetch articles, extract cards. One worker at a time, guarded by a pid file."""

import json
import os
import re
import traceback

from . import capture, config, db, extract, summarize


def _claim_next(con):
    row = con.execute("SELECT id FROM resources WHERE status = 'queued' ORDER BY id LIMIT 1").fetchone()
    if not row:
        return None
    cur = con.execute("UPDATE resources SET status = 'extracting' WHERE id = ? AND status = 'queued'", (row["id"],))
    con.commit()
    return row["id"] if cur.rowcount else _claim_next(con)


def prepare_source(con, rid: int) -> None:
    res = con.execute("SELECT * FROM resources WHERE id = ?", (rid,)).fetchone()
    if res["source_text_path"]:
        return
    title, text = capture.fetch_article(res["url"])
    if not text or len(text.split()) < 30:
        raise RuntimeError("could not extract readable text from the page (paywall, script-only page, or not an article)")
    # Drop citation markers such as [23] or [citation needed] so quotes read cleanly. Quotes are checked
    # against this saved text, so the check stays exact.
    text = re.sub(r"\[(?:\d+|[a-z]|citation needed|note \d+)\]", "", text)
    path = config.sources_dir() / f"{rid}.txt"
    path.write_text(text, encoding="utf-8")
    con.execute("UPDATE resources SET source_text_path = ?, title = COALESCE(?, title) WHERE id = ?", (str(path), title, rid))
    con.commit()


def process_one(rid: int) -> dict:
    con = db.connect()
    try:
        prepare_source(con, rid)
        result = extract.extract_resource(rid)
    except Exception as e:  # keep the queue moving; the digest reports failures
        con.execute("UPDATE resources SET status = 'failed', error = ? WHERE id = ?", (f"{type(e).__name__}: {e}"[:500], rid))
        con.commit()
        traceback.print_exc()
        return {"ok": False, "resource_id": rid, "error": str(e)[:300]}
    try:  # the summary is a convenience; the cards are already saved
        result["summary"] = bool(summarize.summarize_resource(rid).get("ok"))
    except Exception as e:
        result["summary_error"] = f"{type(e).__name__}: {e}"[:200]
    return result


def run(drain: bool = True) -> dict:
    lock = config.home() / "worker.pid"
    config.home().mkdir(parents=True, exist_ok=True)
    if capture.worker_running() and lock.read_text().strip() != str(os.getpid()):
        return {"ok": True, "message": "another worker is already running"}
    lock.write_text(str(os.getpid()))
    done = []
    try:
        con = db.connect()
        while True:
            rid = _claim_next(con)
            if rid is None:
                break
            result = process_one(rid)
            done.append(result)
            print(json.dumps(result), flush=True)
            if not drain:
                break
    finally:
        lock.unlink(missing_ok=True)
    return {"ok": True, "processed": done}
