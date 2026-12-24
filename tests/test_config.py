import httpx

from tt import config, llm

FAKE_KEY = "fake-key-0123456789abcdef0123456789abcdef"


def test_key_file_raw_or_named():
    assert config.parse_key_file(FAKE_KEY + "\n") == FAKE_KEY
    assert config.parse_key_file(f"# comment\nNEBIUS_API_KEY={FAKE_KEY}\n") == FAKE_KEY
    assert config.parse_key_file(f'export TT_API_KEY="{FAKE_KEY}"') == FAKE_KEY
    assert config.parse_key_file("\n\n") is None


def test_dotenv_points_to_key_file(tmp_path, monkeypatch):
    key_file = tmp_path / "key"
    key_file.write_text(FAKE_KEY)
    env = tmp_path / ".env"
    env.write_text(f"TT_PROVIDER=nebius\nTT_MODEL=some/model\nTT_API_KEY_FILE={key_file}\n")
    monkeypatch.setenv("TT_ENV_FILE", str(env))
    assert config.provider() == "nebius" and config.model() == "some/model"
    assert config.api_key() == FAKE_KEY
    monkeypatch.setenv("TT_MODEL", "env/wins")
    assert config.model() == "env/wins"


def test_openai_compatible_request_shape(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_API_KEY", FAKE_KEY)
    seen = {}

    def fake_post(url, json, headers, timeout):
        seen.update(url=url, body=json, headers=headers)
        content = '{"cards": [{"fact": "f", "quote": "q", "signals": [], "area": "history"}]}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    out, stats = llm.chat_json("sys", "user", {"type": "object"}, "m")
    assert seen["url"].endswith("/chat/completions") and seen["headers"]["Authorization"] == f"Bearer {FAKE_KEY}"
    assert seen["body"]["response_format"]["type"] == "json_schema" and seen["body"]["temperature"] == 0
    assert out["cards"][0]["area"] == "history" and stats["prompt_tokens"] == 10


def test_missing_key_fails_loudly():
    try:
        llm.chat_json("s", "u", {}, "m")
    except llm.LLMError as e:
        assert "no API key" in str(e)
    else:
        raise AssertionError("expected LLMError")
