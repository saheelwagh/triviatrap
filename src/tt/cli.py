"""tt: the TriviaTrap command line. Every command prints JSON to stdout so the OpenClaw agent can read it.

    tt init
    tt capture <url or text> [--hint "..."] [--project "..."]   (or --file path.txt, or --stdin)
    tt worker [--once]
    tt extract <resource_id>
    tt digest [--since ISO] [--text]
    tt review <card_id> keep|star|discard|used|note ["text"]      tt review --batch "3k 5s 7d 9n needs a visual"
    tt search [--status kept,starred] [--area ...] [--signal ...] [--project ...] [--unused-at "event"] [--text ...]
    tt stats
    tt status
    tt export --csv [--out file.csv]
"""

import argparse
import json
import sys

from . import capture, config, db, digest, extract, llm, review, search, summarize, worker


def emit(obj: dict, text_only: bool = False) -> None:
    if text_only and "text" in obj:
        sys.stdout.write(obj["text"] + "\n")
    else:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="tt", description="TriviaTrap: source-quoted trivia cards. Never writes questions.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")

    c = sub.add_parser("capture")
    c.add_argument("content", nargs="*", help="a URL or pasted text")
    c.add_argument("--hint")
    c.add_argument("--project")
    c.add_argument("--file", help="read the text from a file (avoids shell quoting)")
    c.add_argument("--stdin", action="store_true")

    w = sub.add_parser("worker")
    w.add_argument("--once", action="store_true")
    w.add_argument("--drain", action="store_true", help="(default) process until the queue is empty")

    e = sub.add_parser("extract")
    e.add_argument("resource_id", type=int)
    e.add_argument("--model")

    d = sub.add_parser("digest")
    d.add_argument("--since")
    d.add_argument("--text", action="store_true", help="print only the message text")
    d.add_argument("--full", action="store_true", help="every card with its quote instead of the summary view")
    d.add_argument("--notify", action="store_true", help="finish summaries and show a desktop notification")
    d.add_argument("--max", type=int)

    sm = sub.add_parser("summarize", help="what / where / when / why / connections for sources")
    sm.add_argument("resource_id", nargs="?", type=int)
    sm.add_argument("--all", action="store_true", help="redo every source, not only those without a summary")

    r = sub.add_parser("review")
    r.add_argument("card_id", nargs="?", type=int)
    r.add_argument("action", nargs="?", choices=["keep", "star", "discard", "note", "used", "archive"])
    r.add_argument("note", nargs="*")
    r.add_argument("--batch", help='decisions like "3k 5s 7d 9n needs a visual"')
    r.add_argument("--area")
    r.add_argument("--project")

    s = sub.add_parser("search")
    s.add_argument("--status", help="comma list: pending,kept,starred,discarded,archived (default kept,starred)")
    s.add_argument("--area")
    s.add_argument("--signal")
    s.add_argument("--project")
    s.add_argument("--unused-at", dest="unused_at")
    s.add_argument("--text")
    s.add_argument("--limit", type=int, default=50)

    sub.add_parser("stats")
    sub.add_parser("status")
    sub.add_parser("check", help="confirm the model provider, key, and model work (never prints the key)")

    x = sub.add_parser("export")
    x.add_argument("--csv", action="store_true", required=True)
    x.add_argument("--out")

    a = p.parse_args(argv)

    if a.cmd == "init":
        db.connect()
        emit({"ok": True, "home": str(config.home()), "db": str(config.db_path()), "model": config.model()})
    elif a.cmd == "capture":
        if a.file:
            raw = open(a.file, encoding="utf-8").read()
        elif a.stdin:
            raw = sys.stdin.read()
        else:
            raw = " ".join(a.content)
        emit(capture.capture(raw, a.hint, a.project))
    elif a.cmd == "worker":
        emit(worker.run(drain=not a.once))
    elif a.cmd == "extract":
        con = db.connect()
        if not con.execute("SELECT 1 FROM resources WHERE id = ?", (a.resource_id,)).fetchone():
            emit({"ok": False, "error": f"no resource #{a.resource_id}"})
            return 1
        worker.prepare_source(con, a.resource_id)
        emit(extract.extract_resource(a.resource_id, a.model))
    elif a.cmd == "digest":
        if a.notify:
            emit(digest.notify())
        else:
            d = digest.build(a.since, a.max)
            if a.full:
                d["text"] = d["full_text"]
            emit(d, text_only=a.text)
    elif a.cmd == "summarize":
        if a.resource_id:
            emit(summarize.summarize_resource(a.resource_id))
        elif a.all:
            rows = db.connect().execute("SELECT id FROM resources WHERE status = 'done' AND source_text_path IS NOT NULL")
            emit({"ok": True, "results": [summarize.summarize_resource(r["id"]) for r in rows.fetchall()]})
        else:
            emit({"ok": True, "results": summarize.summarize_missing()})
    elif a.cmd == "review":
        if a.batch:
            emit(review.apply_batch(a.batch))
        elif a.card_id and a.action:
            emit(review.apply(a.card_id, a.action, " ".join(a.note) or None, a.area, a.project))
        else:
            emit({"ok": False, "error": 'use: tt review <card_id> keep|star|discard|note "text"  or  tt review --batch "3k 5s"'})
            return 1
    elif a.cmd == "search":
        emit(search.search(a.status, a.area, a.signal, a.project, a.unused_at, a.text, a.limit))
    elif a.cmd == "stats":
        emit(search.stats())
    elif a.cmd == "status":
        con = db.connect()
        rows = [db.resource_dict(r) for r in con.execute("SELECT id, kind, url, title, status, error, stats FROM resources ORDER BY id DESC LIMIT 20")]
        emit({"ok": True, "worker_running": capture.worker_running(), "resources": rows})
    elif a.cmd == "export":
        emit(search.export_csv(a.out))
    elif a.cmd == "check":
        result = llm.check()
        emit(result)
        return 0 if result.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
