"""SQLite store: resources, cards, projects, usage, and dropped cards (kept for measurement)."""

import datetime
import json
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS resources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,                 -- text | article
  url TEXT,
  title TEXT,
  source_text_path TEXT,
  hint TEXT,
  project TEXT,
  captured_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued',  -- queued | extracting | done | failed
  error TEXT,
  stats TEXT,
  summary TEXT                            -- JSON: what, where, when, why, connections
);
CREATE TABLE IF NOT EXISTS cards (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  resource_id INTEGER NOT NULL REFERENCES resources(id),
  fact TEXT NOT NULL,
  quote TEXT NOT NULL,
  locator TEXT,
  signals TEXT NOT NULL DEFAULT '[]',
  flags TEXT NOT NULL DEFAULT '[]',
  suggested_area TEXT,
  area TEXT,
  project TEXT,
  status TEXT NOT NULL DEFAULT 'pending',  -- pending | kept | starred | discarded | archived
  note TEXT,
  dup_of INTEGER,
  created_at TEXT NOT NULL,
  reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS projects (name TEXT PRIMARY KEY, date TEXT);
CREATE TABLE IF NOT EXISTS usage (
  card_id INTEGER NOT NULL, event TEXT NOT NULL, date TEXT, PRIMARY KEY (card_id, event)
);
CREATE TABLE IF NOT EXISTS dropped (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  resource_id INTEGER, fact TEXT, quote TEXT, reasons TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS cards_status ON cards(status);
CREATE INDEX IF NOT EXISTS cards_resource ON cards(resource_id);
"""

CARD_STATUSES = ("pending", "kept", "starred", "discarded", "archived")


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    config.home().mkdir(parents=True, exist_ok=True)
    config.sources_dir().mkdir(parents=True, exist_ok=True)
    config.logs_dir().mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.db_path(), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    con.executescript(SCHEMA)
    if "summary" not in {r[1] for r in con.execute("PRAGMA table_info(resources)")}:  # stores made before summaries
        con.execute("ALTER TABLE resources ADD COLUMN summary TEXT")
        con.commit()
    return con


def card_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["signals"] = json.loads(d.get("signals") or "[]")
    d["flags"] = json.loads(d.get("flags") or "[]")
    return d


def resource_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["stats"] = json.loads(d["stats"]) if d.get("stats") else None
    d["summary"] = json.loads(d["summary"]) if d.get("summary") else None
    return d
