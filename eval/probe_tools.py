"""Phase 0 probe: can a hosted model turn chat messages into the right `tt` command through an exec tool?

Sends the skill text as the system prompt and five typical messages to each model, and prints the command each
model would run. Uses tt's own config for the endpoint and key; never prints the key.

    .venv/bin/python eval/probe_tools.py MODEL [MODEL ...]
"""

import concurrent.futures as cf
import json
import pathlib
import sys
import time

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from tt import config  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
SYSTEM = (ROOT / "workspace/AGENTS.md").read_text() + "\n\n" + (ROOT / "workspace/skills/triviatrap/SKILL.md").read_text()
TOOLS = [{"type": "function", "function": {
    "name": "exec", "description": "Run a shell command on the host and return its output.",
    "parameters": {"type": "object", "properties": {"command": {"type": "string", "description": "Shell command"}},
                   "required": ["command"]}}}]
CASES = [
    ("https://en.wikipedia.org/wiki/Emu_War for the Jan 10 offsite", "tt capture"),
    ("Feni is a spirit made only in Goa, from cashew apples or coconut toddy. It got a geographical indication tag in 2009.", "tt capture"),
    ("The world's oldest known recipe is for beer, and the Sumerian tablet that records it cost $5 to copy.", "tt capture"),
    ("3k 5s 7d 9n needs a visual", "tt review --batch"),
    ("starred science cards not used at Jan 10 offsite", "tt search"),
]


def one(model: str, msg: str) -> dict:
    body = {"model": model, "temperature": 0, "max_tokens": 600, "tools": TOOLS, "tool_choice": "auto",
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": msg}]}
    t0 = time.time()
    r = httpx.post(f"{config.base_url()}/chat/completions", json=body,
                   headers={"Authorization": f"Bearer {config.api_key()}"}, timeout=180)
    dt = round(time.time() - t0, 1)
    if r.status_code != 200:
        return {"seconds": dt, "error": f"HTTP {r.status_code}: {r.text[:160]}"}
    m = r.json()["choices"][0]["message"]
    calls = m.get("tool_calls") or []
    if not calls:
        return {"seconds": dt, "command": None, "text": (m.get("content") or "")[:120]}
    args = calls[0]["function"].get("arguments") or "{}"
    try:
        cmd = json.loads(args).get("command")
    except json.JSONDecodeError:
        cmd = f"(bad JSON arguments) {args[:120]}"
    return {"seconds": dt, "command": cmd}


def main(models: list[str]) -> None:
    with cf.ThreadPoolExecutor(max_workers=12) as pool:
        futures = {(m, i): pool.submit(one, m, msg) for m in models for i, (msg, _) in enumerate(CASES)}
    for m in models:
        ok = 0
        print(f"\n== {m}")
        for i, (msg, want) in enumerate(CASES):
            res = futures[(m, i)].result()
            cmd = res.get("command") or ""
            hit = cmd.strip().startswith(want)
            ok += hit
            shown = cmd or res.get("error") or f"(no tool call) {res.get('text')}"
            print(f"  {'✓' if hit else '✗'} {res['seconds']:>5}s  {shown[:150]}")
        print(f"  {ok}/{len(CASES)} correct")


if __name__ == "__main__":
    main(sys.argv[1:])
