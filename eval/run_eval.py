"""Compare a plain prompt with TriviaTrap on the same model, articles, and chunks.

    .venv/bin/python eval/run_eval.py [URL ...]

Per article it runs the real pipeline (fetch, chunk, extract, validate) in a throwaway store, and a plain prompt
("List the trivia in this text.") on the same chunks. Both are capped at 8 items per chunk.

Metrics:
- not in source: items with a number or capitalised name that appears nowhere in the source text. This is a
  proxy for unsupported facts; a person still has to read the rest.
- questions: items phrased as a question.
- recall: only if eval/gold.json exists ({"<url>": ["fact", ...]}): share of gold facts that some item matches
  (rapidfuzz token_set_ratio >= 70).

Writes eval/results.md and eval/out/results.json.
"""

import concurrent.futures as cf
import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["TT_HOME"] = tempfile.mkdtemp(prefix="tt-eval-")
os.environ["TT_NO_WORKER"] = "1"

from rapidfuzz import fuzz  # noqa: E402

from tt import capture, chunk, config, db, extract, llm, validate, worker  # noqa: E402

URLS = [
    "https://en.wikipedia.org/wiki/Emu_War",
    "https://en.wikipedia.org/wiki/Feni_(liquor)",
    "https://en.wikipedia.org/wiki/Basilica_of_Bom_Jesus",
    "https://en.wikipedia.org/wiki/Great_Molasses_Flood",
    "https://en.wikipedia.org/wiki/Dancing_plague_of_1518",
    "https://en.wikipedia.org/wiki/Napoleon_complex",
]
PLAIN_SYSTEM = "List the trivia in this text. Return JSON with a `facts` array of short strings."
PLAIN_SCHEMA = {
    "type": "object",
    "properties": {"facts": {"type": "array", "items": {"type": "string", "maxLength": 300}, "maxItems": 8}},
    "required": ["facts"],
    "additionalProperties": False,
}


def plain(text: str) -> dict:
    items, secs, t_in, t_out = [], 0.0, 0, 0
    for ch in chunk.chunk_text(text, config.chunk_tokens(), config.overlap_tokens()):
        try:
            out, st = llm.chat_json(PLAIN_SYSTEM, f"TEXT:\n{ch}", PLAIN_SCHEMA)
        except Exception as e:  # count a failed chunk as no items
            print("plain chunk failed:", str(e)[:120], file=sys.stderr)
            continue
        items += [f.strip() for f in out.get("facts", []) if isinstance(f, str) and f.strip()]
        secs += st["seconds"]
        t_in += st.get("prompt_tokens") or 0
        t_out += st.get("output_tokens") or 0
    return {"items": items, "seconds": round(secs, 1), "prompt_tokens": t_in, "output_tokens": t_out}


def score(items: list[str], text: str, src_norm: str, gold: list[str] | None) -> dict:
    out = {
        "count": len(items),
        "not_in_source": sum(1 for f in items if validate.missing_numbers_and_names(f, text, src_norm)),
        "questions": sum(1 for f in items if validate.is_question(f)),
    }
    if gold:
        hit = sum(1 for g in gold if any(fuzz.token_set_ratio(validate.normalize(g), validate.normalize(f)) >= 70 for f in items))
        out["recall"] = round(hit / len(gold), 2)
    return out


def one(url: str, gold: dict) -> dict:
    rid = capture.capture(url)["resource_id"]
    con = db.connect()
    worker.prepare_source(con, rid)
    row = con.execute("SELECT * FROM resources WHERE id = ?", (rid,)).fetchone()
    text = pathlib.Path(row["source_text_path"]).read_text(encoding="utf-8")
    src_norm = validate.normalize(text)
    tt_stats = extract.extract_resource(rid)
    cards = [r["fact"] for r in con.execute("SELECT fact FROM cards WHERE resource_id = ?", (rid,))]
    reasons: dict[str, int] = {}
    for r in con.execute("SELECT reasons FROM dropped WHERE resource_id = ?", (rid,)):
        for x in json.loads(r["reasons"]):
            k = x.split(":")[0]
            reasons[k] = reasons.get(k, 0) + 1
    p = plain(text)
    g = gold.get(url)
    return {
        "url": url,
        "title": row["title"],
        "words": len(text.split()),
        "triviatrap": {**score(cards, text, src_norm, g), "proposed": tt_stats["proposed"], "dropped_by": reasons,
                       "seconds": tt_stats["seconds"], "prompt_tokens": tt_stats["prompt_tokens"],
                       "output_tokens": tt_stats["output_tokens"], "cards": cards},
        "plain": {**score(p["items"], text, src_norm, g), "seconds": p["seconds"], "prompt_tokens": p["prompt_tokens"],
                  "output_tokens": p["output_tokens"], "items": p["items"]},
    }


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({round(100 * a / b) if b else 0}%)"


def main(urls: list[str]) -> None:
    gold_path = ROOT / "eval/gold.json"
    gold = json.loads(gold_path.read_text()) if gold_path.exists() else {}
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda u: one(u, gold), urls))
    lines = [
        f"Model: `{config.model()}` via {config.provider()}, temperature 0, chunks of {config.chunk_tokens()} tokens, "
        "both runs capped at 8 items per chunk.",
        "",
        "| Article | Words | TriviaTrap cards kept / proposed | TriviaTrap: number or name not in source | "
        "Plain prompt items | Plain: number or name not in source | Plain: phrased as a question |",
        "|---|---|---|---|---|---|---|",
    ]
    tot = {"tt": 0, "tt_bad": 0, "pl": 0, "pl_bad": 0, "pl_q": 0, "prop": 0}
    for r in results:
        t, p = r["triviatrap"], r["plain"]
        lines.append(f"| {r['title']} | {r['words']:,} | {t['count']} / {t['proposed']} | {t['not_in_source']} | "
                     f"{p['count']} | {p['not_in_source']} | {p['questions']} |")
        tot["tt"] += t["count"]; tot["tt_bad"] += t["not_in_source"]; tot["prop"] += t["proposed"]
        tot["pl"] += p["count"]; tot["pl_bad"] += p["not_in_source"]; tot["pl_q"] += p["questions"]
    lines.append(f"| **Total** | | {tot['tt']} / {tot['prop']} | {pct(tot['tt_bad'], tot['tt'])} | {tot['pl']} | "
                 f"{pct(tot['pl_bad'], tot['pl'])} | {tot['pl_q']} |")
    drops: dict[str, int] = {}
    for r in results:
        for k, v in r["triviatrap"]["dropped_by"].items():
            drops[k] = drops.get(k, 0) + v
    lines += ["", "TriviaTrap drops by reason: " + (", ".join(f"{k} {v}" for k, v in sorted(drops.items())) or "none")]
    secs_t = round(sum(r["triviatrap"]["seconds"] for r in results), 1)
    secs_p = round(sum(r["plain"]["seconds"] for r in results), 1)
    tok_t = sum(r["triviatrap"]["prompt_tokens"] + r["triviatrap"]["output_tokens"] for r in results)
    lines.append(f"Model time: TriviaTrap {secs_t} s, plain {secs_p} s. Tokens: TriviaTrap {tok_t:,}.")
    if gold:
        lines.append("Recall against the hand-made list: " + ", ".join(
            f"{r['title']}: TriviaTrap {r['triviatrap'].get('recall')}, plain {r['plain'].get('recall')}" for r in results))
    md = "\n".join(lines) + "\n"
    (ROOT / "eval/out").mkdir(parents=True, exist_ok=True)
    (ROOT / "eval/out/results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
    (ROOT / "eval/results.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main(sys.argv[1:] or URLS)
