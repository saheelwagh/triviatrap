"""Save a resource (pasted text or article URL) and queue it. Fetching and extraction happen in the worker."""

import datetime
import os
import re
import subprocess
import sys
from pathlib import Path

import httpx

from . import config, db

URL_RE = re.compile(r"https?://[^\s<>\"']+")


def _project_from_hint(con, hint: str | None) -> str | None:
    if not hint:
        return None
    for row in con.execute("SELECT name FROM projects"):
        if row["name"].lower() in hint.lower():
            return row["name"]
    m = re.search(r"\bproject\s*[:=]\s*([^,.;!?]+)", hint, re.IGNORECASE) or re.search(
        r"\bfor (?:the |our |my )?([^,.;:!?]+)", hint, re.IGNORECASE
    )
    if not m:
        return None
    name = " ".join(m.group(1).split()[:6]).strip()
    return name or None


def capture(raw: str, hint: str | None = None, project: str | None = None) -> dict:
    raw = (raw or "").strip()
    if not raw:
        return {"ok": False, "error": "nothing to capture"}
    con = db.connect()
    urls = URL_RE.findall(raw)
    rest = URL_RE.sub(" ", raw).strip()
    if urls and len(rest) < 200:  # a link, maybe with a short hint like "for the Jan 10 offsite"
        url = urls[0].rstrip(".,;:!?")
        while url.endswith(")") and url.count("(") < url.count(")"):  # "(see https://x/y)" but keep Feni_(liquor)
            url = url[:-1]
        kind, text = "article", None
        hint = hint or (rest or None)
    else:
        kind, url, text = "text", None, raw
    project = project or _project_from_hint(con, hint)
    if project:
        con.execute("INSERT OR IGNORE INTO projects (name) VALUES (?)", (project,))
    if url:
        dup = con.execute("SELECT id, status FROM resources WHERE url = ?", (url,)).fetchone()
        if dup:
            return {"ok": True, "duplicate": True, "resource_id": dup["id"], "status": dup["status"],
                    "message": f"Already captured as #{dup['id']} ({dup['status']})."}
    cur = con.execute(
        "INSERT INTO resources (kind, url, hint, project, captured_at, status) VALUES (?,?,?,?,?, 'queued')",
        (kind, url, hint, project, db.now()),
    )
    rid = cur.lastrowid
    if text is not None:
        path = config.sources_dir() / f"{rid}.txt"
        path.write_text(text, encoding="utf-8")
        title = " ".join(text.split()[:8]) + ("…" if len(text.split()) > 8 else "")
        con.execute("UPDATE resources SET source_text_path = ?, title = ? WHERE id = ?", (str(path), title, rid))
    con.commit()
    today = datetime.datetime.now().astimezone().strftime("%Y-%m-%d")
    n_today = sum(
        1 for r in con.execute("SELECT captured_at FROM resources")
        if datetime.datetime.fromisoformat(r["captured_at"]).astimezone().strftime("%Y-%m-%d") == today
    )
    started = start_worker()
    return {
        "ok": True,
        "resource_id": rid,
        "kind": kind,
        "url": url,
        "project": project,
        "worker_started": started,
        "message": f"Got it, {n_today} item{'s' if n_today != 1 else ''} today.",
    }


def fetch_article(url: str) -> tuple[str | None, str]:
    """Download a page and pull the main text with trafilatura. Returns (title, text)."""
    import trafilatura

    r = httpx.get(url, follow_redirects=True, timeout=30, headers={"User-Agent": "Mozilla/5.0 (TriviaTrap)"})
    r.raise_for_status()
    ctype = r.headers.get("content-type", "")
    if "pdf" in ctype or url.lower().endswith(".pdf"):
        import io

        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(r.content))
        return None, "\n\n".join((p.extract_text() or "") for p in reader.pages)
    html = r.text
    text = trafilatura.extract(html, include_comments=False, include_tables=False, favor_precision=True) or ""
    meta = trafilatura.extract_metadata(html)
    return (meta.title if meta else None), text


def _lock_path() -> Path:
    return config.home() / "worker.pid"


def worker_running() -> bool:
    p = _lock_path()
    if not p.exists():
        return False
    try:
        os.kill(int(p.read_text().strip()), 0)
        return True
    except (ValueError, ProcessLookupError, PermissionError):
        return False


def start_worker() -> bool:
    """Start `tt worker --drain` in its own session so it outlives the command that queued the work."""
    if os.environ.get("TT_NO_WORKER") or worker_running():
        return False
    log = open(config.logs_dir() / "worker.log", "a")
    subprocess.Popen(
        [sys.executable, "-m", "tt.cli", "worker", "--drain"],
        stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True, env=os.environ.copy(),
    )
    return True
