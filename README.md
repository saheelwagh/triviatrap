# TriviaTrap

An OpenClaw agent for quizmasters. During the day you share links and facts with a Telegram bot and carry on.
TriviaTrap pulls every usable fact out of each source as a card, with a quote from the source that proves it.
At 9 PM it sends one digest; you reply with short codes to keep, star, or discard cards. Kept cards are filed
by event and topic so you can find them when you write a quiz. **It never writes quiz questions.** You do.

It follows the CODE workflow: **Capture** (share to the bot), **Organize** (cards filed by project and area),
**Distill** (the first pass is automatic; you finish it in review), **Express** (search your cards and write).

## How it works

```mermaid
flowchart LR
    T["Telegram<br/>@your_bot"] --> G["OpenClaw Gateway<br/>agent (Qwen3 30B) + triviatrap skill"]
    G -->|one exec call per message| C["tt CLI (Python)"]
    C --> Q[("SQLite<br/>resources, cards,<br/>projects, usage")]
    C -->|background worker| X["fetch article<br/>chunk ~2,500 tokens<br/>extract with a JSON schema"]
    X --> M["Nebius Token Factory<br/>gpt-oss-120b"]
    X --> V{"checks in code"}
    V -- "fails" --> D[("dropped, with the reason")]
    V -- "passes" --> Q
    S["OpenClaw automation<br/>9 PM daily"] -->|tt digest| C
    S -->|desktop notification| N["Mac notification"]
```

- **OpenClaw** receives Telegram messages, and its agent (`Qwen3-30B-A3B-Instruct-2507` on Nebius) turns each
  one into exactly one `tt` command. OpenClaw delivers the replies and runs a 9 PM job that finishes the source
  summaries and shows a desktop notification. You read the digest on the laptop with `tt digest --text`;
  Telegram stays for input.
- **Summaries:** after extraction, one more model call writes five short lines per source: what, where, when,
  why, and connections. Each line is checked like a card: a number or name that is not in the source drops it.
- **`tt`** does all the deterministic work and holds the model calls, with strict schemas. Every command prints
  JSON. Extraction runs in a background worker, so the bot answers "Got it, 3 items today." at once.
- **Only `tt` can run.** The exec policy is an allowlist with a single entry, and any other command is refused
  without asking. The agent has one tool (`exec`) and one skill.

### The checks every card must pass

1. The quote appears in the source text, after normalising whitespace, case, quotes, and dashes. A narrow fuzzy
   fallback (rapidfuzz, 95) forgives line-break hyphens only.
2. Every number and every capitalised name in the fact also appears in the quote. If the model quoted part of a
   sentence, `tt` widens the quote to the whole sentence, plus at most one sentence before or after, copied
   exactly from the source. The article's title counts as context.
3. The fact is a statement, not a question.
4. The JSON matches the schema. A bad response is retried once, then that chunk is skipped and the skip recorded.

Cards that pass are checked for near-duplicates against the whole store (flagged with `dup_of`, never deleted),
flagged when stale-prone ("tallest", "first", "record", recent years), given signals (surprising number, record,
origin, name link, visual potential, local connection, myth suspect), and given a suggested area. Every card is
labelled **source-quoted, not independently verified**.

### No questions, in three places

- The extraction schema has no question field.
- The prompt forbids questions.
- A post-check drops any card whose fact is phrased as a question.

## Using it

| You send | What happens |
|---|---|
| `https://en.wikipedia.org/wiki/Emu_War for the Jan 10 offsite` | Saved and queued, filed under project "Jan 10 offsite". Reply: "Got it, 1 item today." |
| A pasted fact or paragraph | Saved as text and queued |
| (9 PM) | A desktop notification. `tt digest --text` lists each source as What / Where / When / Why / Connections plus its card numbers; `tt digest --full` shows every card with its quote |
| `14k 15s 16d 17n needs a visual` | Card 14 kept, 15 starred, 16 discarded, 17 kept with a note |
| `starred science cards not used at Jan 10 offsite` | The matching cards, facts only |
| `used 12 at Jan 10 offsite` | Card 12 recorded as used there and archived |

Unreviewed cards carry over to the next digest. Every command also works in a terminal:

```bash
tt capture "https://en.wikipedia.org/wiki/Emu_War" --hint "for the Jan 10 offsite"
tt digest --text
tt review --batch "1k 2s 3d"
tt search --status starred --area history --unused-at "Jan 10 offsite"
tt stats
tt export --csv --out cards.csv
```

## Setup (macOS; Linux is the same apart from the installers)

You need Python 3.12 or newer with [uv](https://docs.astral.sh/uv/), Node 24.24+ or 26.15.1+, a Nebius Token
Factory API key, and a Telegram bot token from [@BotFather](https://t.me/BotFather).

1. **Install `tt`**

   ```bash
   uv venv --python 3.14 .venv
   uv pip install --python .venv/bin/python -e ".[test]"
   mkdir -p ~/.local/bin && ln -sf "$PWD/.venv/bin/tt" ~/.local/bin/tt   # ~/.local/bin must be on PATH
   .venv/bin/python -m pytest                                           # unit tests, no network
   ```

2. **Model key.** Put the Nebius key alone in a private file, then point `.env` at it:

   ```bash
   chmod 600 /path/to/nebius-key
   cp .env.example .env        # set TT_API_KEY_FILE=/path/to/nebius-key
   tt check                    # confirms the key and model work; never prints the key
   ```

3. **OpenClaw**

   ```bash
   npm install -g openclaw@latest --allow-scripts=openclaw
   openclaw onboard --non-interactive --accept-risk --mode local --auth-choice skip \
     --workspace "$PWD/workspace" --gateway-bind loopback --skip-daemon --skip-health \
     --skip-bootstrap --skip-skills --skip-channels --skip-search --skip-hooks --skip-ui
   openclaw config set agents.entries.main.workspace "$PWD/workspace"
   openclaw config set secrets.providers.nebius_key --json '{"source":"file","path":"/path/to/nebius-key","mode":"singleValue"}'
   openclaw config set models.providers.nebius --json '{"baseUrl":"https://api.tokenfactory.nebius.com/v1","api":"openai-completions","apiKey":{"source":"file","provider":"nebius_key","id":"value"},"models":[{"id":"Qwen/Qwen3-30B-A3B-Instruct-2507","name":"Qwen3 30B A3B Instruct 2507","reasoning":false,"input":["text"],"contextWindow":131072,"maxTokens":8192,"compat":{"supportsUsageInStreaming":true}}]}'
   openclaw config set agents.defaults.model "nebius/Qwen/Qwen3-30B-A3B-Instruct-2507"
   openclaw config set agents.defaults.skills --json '["triviatrap"]'
   openclaw config set tools.allow --json '["exec"]'
   openclaw config set tools.toolSearch false --strict-json
   openclaw config set tools.exec.mode allowlist
   ```

   Allow only `tt` (replace the path with the output of `command -v tt`):

   ```bash
   cat > /tmp/tt-approvals.json <<'EOF'
   {"version": 1,
    "defaults": {"security": "allowlist", "ask": "off", "askFallback": "deny"},
    "agents": {"main": {"security": "allowlist", "ask": "off", "askFallback": "deny", "autoAllowSkills": false,
      "allowlist": [{"pattern": "tt"}, {"pattern": "/Users/you/.local/bin/tt"}]}}}
   EOF
   openclaw approvals set --file /tmp/tt-approvals.json
   ```

4. **Telegram.** Put the bot token alone in a private file (`chmod 600`), then:

   ```bash
   openclaw config set channels.telegram --json '{"enabled":true,"tokenFile":"/path/to/bot-token","dmPolicy":"pairing"}'
   openclaw config set bindings --json '[{"agentId":"main","match":{"channel":"telegram","accountId":"default"}}]'
   sh run-gateway.sh           # keep this terminal open; caffeinate stops the Mac from sleeping
   ```

   Message your bot. It replies with a pairing code. Approve it from another terminal:
   `openclaw pairing approve telegram <CODE>`. The output shows your Telegram ID.

5. **The 9 PM digest**

   ```bash
   openclaw automations add --name triviatrap-digest --cron "0 21 * * *" --tz Asia/Kolkata --exact \
     --agent main --session isolated --command-argv "[\"$HOME/.local/bin/tt\",\"digest\",\"--notify\"]" --no-deliver
   openclaw automations run <JOB_ID>     # shows the notification now
   tt digest --text                      # read the digest
   ```

## Measurement

Six Wikipedia articles (12,957 words), one run each, on 24 Dec 2026. Both runs use the same model
(`gpt-oss-120b`, temperature 0) and the same chunks. The plain run asks "List the trivia in this text." and
gets back a JSON list of strings. Reproduce with `.venv/bin/python eval/run_eval.py`.

| Article | Words | TriviaTrap cards kept / proposed | Kept cards with a number or name not in the source | Plain prompt items | Plain items with a number or name not in the source | Plain items phrased as a question |
|---|---|---|---|---|---|---|
| Emu War | 2,912 | 9 / 12 | 0 | 16 | 0 | 0 |
| Feni (liquor) | 2,238 | 9 / 12 | 0 | 16 | 0 | 0 |
| Basilica of Bom Jesus | 513 | 5 / 6 | 0 | 8 | 0 | 0 |
| Great Molasses Flood | 3,643 | 10 / 18 | 0 | 24 | 1 | 0 |
| Dancing plague of 1518 | 2,385 | 9 / 12 | 0 | 16 | 0 | 1 |
| Napoleon complex | 1,266 | 5 / 6 | 0 | 8 | 0 | 0 |
| **Total** | | **47 / 66** | **0** | **88** | **1** | **1** |

- The model proposed 66 cards with quotes. 10 quotes (15%) did not appear in the source, and 11 more cards
  (17%) stated a name or number that their quote did not contain. TriviaTrap dropped all 21. Each of the 47
  kept cards carries a quote found in the source and the paragraph it came from.
- The plain prompt returned 88 items with no quotes, so each one has to be checked by hand. By the same rough
  test (a number or capitalised name that appears nowhere in the source), 1 had an unsupported detail. One was
  phrased as a question.
- Recall needs a hand-made list of the trivia in each article (`eval/gold.json`), which is not done yet.
  Until then, the plain prompt's higher count says nothing about how many of its items are usable.
- Model time for all six articles: 33 s for TriviaTrap, 19 s for the plain prompt. TriviaTrap used 33,774 tokens.
- This is a small sample: six articles, one model, one run each.

## Choices and findings

- **Hosted model, not local.** The first plan used Ollama on the laptop (an 8 GB M1). llama3.2 took 181 seconds
  for one Wikipedia article, and gemma4:e4b did not finish a short test call in over 6 minutes. On Nebius Token
  Factory, gpt-oss-120b extracts the same article in 5 to 8 seconds. Local models still work:
  `TT_PROVIDER=ollama` in `.env`.
- **Choosing the agent model.** Five Nebius models were each sent the same five messages (two links, two facts
  with an apostrophe and `$5`, a review reply, a search). All five picked the right `tt` command every time
  (`eval/probe_tools.py`). In longer conversations through OpenClaw, gpt-oss-120b failed from the second
  message on (OpenClaw reported a format error), so the agent runs on Qwen3-30B-A3B-Instruct-2507. It handled a
  full rehearsal (captures, a question request, review codes, searches) and replies in 4 to 8 seconds.
  Extraction stays on gpt-oss-120b, which `tt` calls directly.
- **Reasoning models and output limits.** DeepSeek, GLM, and Kimi spent a 1,600-token output limit on
  reasoning and returned nothing. `tt` now allows 4,000 tokens, asks gpt-oss for low reasoning effort, and
  reports a truncated answer instead of skipping silently.
- **Review by typed codes.** OpenClaw supports Telegram inline buttons, but the digest is posted by a scheduled
  command (no model call), so it is plain text. Buttons are future work.

## Limits

- It runs on the author's laptop only. Judges cannot message the bot; the demo video and these steps show it.
- The laptop must stay awake and plugged in for the 9 PM digest.
- Cards are checked against their own source, not against other sources. A source can be wrong.
- The numbers-and-names check looks at digits and capitalised words, so a fact can still distort a quote
  without adding a new name or number. Read the quote before you use a card.
- Articles only: no Instagram, video, images, or screenshots in this version. PDFs work if text can be extracted.
- One Gateway is one trust domain. Run it for yourself, not for a group of strangers.

## Disclosure

- Models: Nebius Token Factory, billed per token. `openai/gpt-oss-120b` for extraction and
  `Qwen/Qwen3-30B-A3B-Instruct-2507` for the OpenClaw agent.
- Libraries: OpenClaw, httpx, pydantic, rapidfuzz, trafilatura, pypdf, pytest.
- Pre-existing work: the Quiz Labs quiz workflow and site ([thequizlabs.com](https://thequizlabs.com)).
- Code written with help from an AI coding assistant.

## License

MIT. See [LICENSE](LICENSE).
