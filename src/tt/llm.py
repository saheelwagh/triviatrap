"""Model calls over plain HTTP with structured output. No SDK.

TT_PROVIDER=nebius (default) or any OpenAI-compatible server: POST {TT_BASE_URL}/chat/completions with
response_format json_schema. TT_PROVIDER=ollama: POST {TT_OLLAMA_URL}/api/chat with `format` set to the schema.
"""

import json
import re
import time

import httpx

from . import config


class LLMError(RuntimeError):
    pass


class TruncatedOutput(LLMError):
    """The model stopped at the output limit before writing any answer (reasoning models do this)."""


def chat_json(system: str, user: str, schema: dict, model: str | None = None) -> tuple[dict, dict]:
    """Return (parsed JSON, stats). Raises LLMError for HTTP errors so a bad key fails loudly."""
    model = model or config.model()
    if config.provider() == "ollama":
        return _ollama(system, user, schema, model)
    return _openai_compatible(system, user, schema, model)


def _parse(content: str) -> dict:
    text = (content or "").strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return json.loads(fence.group(1) if fence else text)


def _openai_compatible(system: str, user: str, schema: dict, model: str) -> tuple[dict, dict]:
    key = config.api_key()
    if not key:
        raise LLMError("no API key: set TT_API_KEY_FILE or TT_API_KEY (see .env.example)")
    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": config.num_predict(),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "cards", "schema": schema, "strict": True}},
    }
    if config.reasoning_effort():
        body["reasoning_effort"] = config.reasoning_effort()
    t0 = time.time()
    for attempt in range(3):
        r = httpx.post(f"{config.base_url()}/chat/completions", json=body,
                       headers={"Authorization": f"Bearer {key}"}, timeout=config.llm_timeout())
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
            time.sleep(3 * (attempt + 1))
            continue
        break
    if r.status_code >= 400:
        raise LLMError(f"HTTP {r.status_code} from {config.base_url()}: {r.text[:300]}")
    data = r.json()
    usage = data.get("usage") or {}
    stats = {"model": model, "seconds": round(time.time() - t0, 1),
             "prompt_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")}
    choice = data["choices"][0]
    content = choice["message"].get("content") or ""
    if not content.strip() and choice.get("finish_reason") == "length":
        raise TruncatedOutput(f"{model} used all {config.num_predict()} output tokens before answering (reasoning); "
                              "raise TT_NUM_PREDICT, set TT_REASONING_EFFORT=low, or use a non-reasoning model")
    return _parse(content), stats


def _ollama(system: str, user: str, schema: dict, model: str) -> tuple[dict, dict]:
    body = {
        "model": model,
        "stream": False,
        "format": schema,
        "keep_alive": config.keep_alive(),
        # num_ctx is set on every call: Ollama's default context is small and silently truncates long input.
        "options": {"temperature": 0, "num_ctx": config.num_ctx(), "num_predict": config.num_predict()},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    if model.startswith(("gemma4", "qwen3", "deepseek-r1")):
        body["think"] = False  # thinking models default to thinking, which is slow and not needed here
    t0 = time.time()
    r = httpx.post(f"{config.ollama_url()}/api/chat", json=body, timeout=config.llm_timeout())
    if r.status_code >= 400:
        raise LLMError(f"HTTP {r.status_code} from Ollama: {r.text[:300]}")
    data = r.json()
    stats = {"model": model, "seconds": round(time.time() - t0, 1),
             "prompt_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count")}
    return _parse(data["message"]["content"]), stats


def check() -> dict:
    """Confirm the provider is reachable, the key works, and the configured model exists. Never prints the key."""
    out = {"provider": config.provider(), "model": config.model()}
    if config.provider() == "ollama":
        try:
            names = [m["name"] for m in httpx.get(f"{config.ollama_url()}/api/tags", timeout=10).json().get("models", [])]
        except httpx.HTTPError as e:
            return {**out, "ok": False, "error": f"Ollama not reachable: {e}"}
        return {**out, "ok": config.model() in names, "models": names}
    key = config.api_key()
    out.update(base_url=config.base_url(), api_key_found=bool(key))
    if not key:
        return {**out, "ok": False, "error": "no API key: set TT_API_KEY_FILE or TT_API_KEY (see .env.example)"}
    r = httpx.get(f"{config.base_url()}/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
    out["http_status"] = r.status_code
    if r.status_code != 200:
        return {**out, "ok": False, "error": r.text[:200]}
    ids = sorted(m["id"] for m in r.json().get("data", []))
    return {**out, "ok": config.model() in ids, "model_available": config.model() in ids, "models": ids}
