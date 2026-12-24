"""Settings come from environment variables or a .env file, read at call time so tests can override them.

The API key is never stored in .env by default: TT_API_KEY_FILE points to a private file that holds it.
"""

import os
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
NEBIUS_BASE_URL = "https://api.tokenfactory.nebius.com/v1"
# Fastest with clean cards in a four-model comparison on 2026-12-24 (Emu War article: 7.9 s, 8 of 12 cards kept).
DEFAULT_NEBIUS_MODEL = "openai/gpt-oss-120b"


def _dotenv_paths() -> list[Path]:
    explicit = os.environ.get("TT_ENV_FILE", "").strip()
    if explicit:
        return [Path(explicit).expanduser()]
    return [PROJECT_ROOT / ".env", Path.home() / ".triviatrap" / ".env"]


def _dotenv() -> dict[str, str]:
    for p in _dotenv_paths():
        if p.is_file():
            out = {}
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip().removeprefix("export ").strip()] = v.strip().strip("\"'")
            return out
    return {}


def _env(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    return _dotenv().get(name, "").strip() or default


def home() -> Path:
    return Path(_env("TT_HOME", str(Path.home() / ".triviatrap"))).expanduser()


def db_path() -> Path:
    return home() / "triviatrap.sqlite"


def sources_dir() -> Path:
    return home() / "sources"


def logs_dir() -> Path:
    return home() / "logs"


def provider() -> str:
    """nebius (default; any OpenAI-compatible server works) or ollama."""
    return _env("TT_PROVIDER", "nebius").lower()


def base_url() -> str:
    return _env("TT_BASE_URL", NEBIUS_BASE_URL).rstrip("/")


def model() -> str:
    return _env("TT_MODEL", "llama3.2:latest" if provider() == "ollama" else DEFAULT_NEBIUS_MODEL)


_KEY_LINE = re.compile(r"^(?:export\s+)?[A-Z][A-Z0-9_]{0,63}\s*=\s*(.+)$")


def parse_key_file(text: str) -> str | None:
    """Accept a file holding only the key, or a line such as NEBIUS_API_KEY=... ."""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _KEY_LINE.match(line)
        value = (m.group(1) if m else line).strip().strip("\"'")
        if value:
            return value
    return None


def api_key() -> str | None:
    direct = _env("TT_API_KEY", "") or os.environ.get("NEBIUS_API_KEY", "").strip()
    if direct:
        return direct
    path = _env("TT_API_KEY_FILE", "")
    if not path:
        return None
    p = Path(path).expanduser()
    return parse_key_file(p.read_text(encoding="utf-8")) if p.is_file() else None


def ollama_url() -> str:
    return _env("TT_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")


def num_ctx() -> int:
    return int(_env("TT_NUM_CTX", "8192"))


def chunk_tokens() -> int:
    # Hosted models take the spec's 2,500-token chunks. On an 8 GB M1, llama3.2 wrote ~21 tokens/s, so local runs use 1,500.
    return int(_env("TT_CHUNK_TOKENS", "1500" if provider() == "ollama" else "2500"))


def overlap_tokens() -> int:
    return int(_env("TT_OVERLAP_TOKENS", "200"))


def num_predict() -> int:
    return int(_env("TT_NUM_PREDICT", "1600" if provider() == "ollama" else "4000"))


def reasoning_effort() -> str:
    """For reasoning models on OpenAI-compatible servers: low | medium | high. gpt-oss defaults to low, which is
    enough for extraction; without a limit, reasoning models can spend the whole output budget before answering."""
    default = "low" if provider() != "ollama" and model().startswith("openai/gpt-oss") else ""
    return _env("TT_REASONING_EFFORT", default)


def keep_alive() -> str:
    return _env("TT_KEEP_ALIVE", "30m")


def llm_timeout() -> float:
    return float(_env("TT_LLM_TIMEOUT", "300"))


def digest_max_cards() -> int:
    return int(_env("TT_DIGEST_MAX_CARDS", "200"))


def port() -> int:
    return int(_env("TT_PORT", "8765"))


def digest_url() -> str:
    return f"http://127.0.0.1:{port()}/"
