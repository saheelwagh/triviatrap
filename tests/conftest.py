import pytest


@pytest.fixture(autouse=True)
def hermetic_env(tmp_path, monkeypatch):
    """Keep tests away from the real .env, key file, store, and background worker."""
    monkeypatch.setenv("TT_ENV_FILE", str(tmp_path / "no-such.env"))
    monkeypatch.setenv("TT_HOME", str(tmp_path / "tt"))
    monkeypatch.setenv("TT_NO_WORKER", "1")
    for name in ("TT_API_KEY", "TT_API_KEY_FILE", "NEBIUS_API_KEY", "TT_PROVIDER", "TT_MODEL", "TT_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
