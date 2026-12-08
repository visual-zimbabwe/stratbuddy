"""Tests for StratBuddy configuration and credentials."""

from pathlib import Path

from stratbuddy.config import (
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT_SECONDS,
    load_config,
    load_credentials,
    save_credentials,
)


def test_default_config_creation_and_overrides(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg = load_config(global_config_path=cfg_path)
    assert cfg_path.exists()
    assert cfg.model == DEFAULT_MODEL
    assert cfg.timeout_seconds == DEFAULT_TIMEOUT_SECONDS

    cfg_path.write_text(
        'model = "gemini-4-neon-high"\ntimeout_seconds = 240\n',
        encoding="utf-8",
    )
    cfg2 = load_config(
        global_config_path=cfg_path,
        cli_overrides={"model": "claude-sonnet-5-5-medium"},
    )
    assert cfg2.model == "claude-sonnet-5-5-medium"
    assert cfg2.timeout_seconds == 240


def test_credentials_save_and_load(tmp_path: Path, monkeypatch) -> None:
    cred_path = tmp_path / "credentials.toml"
    save_credentials("trader@example.com", "secret123", credentials_path=cred_path)
    assert cred_path.exists()
    assert (cred_path.stat().st_mode & 0o777) == 0o600

    monkeypatch.delenv("STRATBUDDY_EMAIL", raising=False)
    monkeypatch.delenv("STRATBUDDY_PASSWORD", raising=False)
    creds = load_credentials(credentials_path=cred_path)
    assert creds.email == "trader@example.com"
    assert creds.password == "secret123"

    monkeypatch.setenv("STRATBUDDY_EMAIL", "env@example.com")
    creds_env = load_credentials(credentials_path=cred_path)
    assert creds_env.email == "env@example.com"
    assert creds_env.password == "secret123"
