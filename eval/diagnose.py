"""Debug helper: show dropped cards for a store, and the raw model response for one chunk. Never prints the key.

    .venv/bin/python eval/diagnose.py dropped STORE_DIR [STORE_DIR ...]
    .venv/bin/python eval/diagnose.py raw SOURCE_TXT MODEL [MODEL ...]
"""

import json
import pathlib
import sqlite3
import sys

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from tt import chunk, config, extract  # noqa: E402


def dropped(stores: list[str]) -> None:
    for h in stores:
        con = sqlite3.connect(pathlib.Path(h) / "triviatrap.sqlite")
        con.row_factory = sqlite3.Row
        print("==", h)
        for r in con.execute("SELECT fact, quote, reasons FROM dropped LIMIT 8"):
            print(" x", r["fact"][:110])
            print("   quote:", (r["quote"] or "")[:140])
            print("   why:", r["reasons"])


def raw(source: str, models: list[str]) -> None:
    text = pathlib.Path(source).read_text(encoding="utf-8")
    ch = chunk.chunk_text(text, config.chunk_tokens(), config.overlap_tokens())[0]
    for model in models:
        body = {"model": model, "temperature": 0, "max_tokens": config.num_predict(),
                "messages": [{"role": "system", "content": extract.SYSTEM}, {"role": "user", "content": "TEXT:\n" + ch}],
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "cards", "schema": extract.SCHEMA, "strict": True}}}
        r = httpx.post(f"{config.base_url()}/chat/completions", json=body,
                       headers={"Authorization": f"Bearer {config.api_key()}"}, timeout=180)
        print("--", model, "HTTP", r.status_code)
        if r.status_code != 200:
            print("  ", r.text[:300])
            continue
        d = r.json()
        c = d["choices"][0]
        m = c["message"]
        reasoning = m.get("reasoning_content") or m.get("reasoning") or ""
        print("   finish:", c.get("finish_reason"), "| keys:", sorted(m.keys()), "| usage:", d.get("usage"))
        print("   reasoning chars:", len(reasoning))
        print("   content:", repr((m.get("content") or "")[:240]))


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "dropped":
        dropped(sys.argv[2:])
    elif len(sys.argv) > 3 and sys.argv[1] == "raw":
        raw(sys.argv[2], sys.argv[3:])
    else:
        print(__doc__)
