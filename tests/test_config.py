import logging

import pytest

from nieuwsbot.config import ConfigError, load_secrets, load_settings
from nieuwsbot.logging_setup import SecretFilter


def test_load_settings_defaults(config_dir):
    s = load_settings(config_dir)
    assert s.frequency == "daily"
    assert s.current_lookback_hours == 24
    assert s.wordpress.status == "publish"          # standaard in config.yaml
    assert s.sources and all(src.url for src in s.sources)


def test_status_fallback_is_draft():
    """Zonder instelling in config.yaml valt de code terug op draft."""
    from nieuwsbot.config import Settings
    assert Settings().wordpress.status == "draft"


def test_frequency_override(config_dir):
    s = load_settings(config_dir, frequency="weekly")
    assert s.current_lookback_hours == 168


def test_invalid_frequency(config_dir):
    p = config_dir / "config.yaml"
    p.write_text(p.read_text().replace("frequency: daily", "frequency: hourly"))
    with pytest.raises(ConfigError):
        load_settings(config_dir)


def test_missing_config_file(tmp_path):
    with pytest.raises(ConfigError, match="niet gevonden"):
        load_settings(tmp_path)


def test_missing_secrets_named(tmp_path):
    secrets = load_secrets(tmp_path / ".env")
    with pytest.raises(ConfigError) as exc:
        secrets.require("anthropic_api_key", "wp_user")
    assert "ANTHROPIC_API_KEY" in str(exc.value)
    assert "WP_USER" in str(exc.value)


def test_secrets_from_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "ANTHROPIC_API_KEY=sk-test-123456\nWP_URL=https://wp.example.nl\n"
        "WP_USER=bot\nWP_APP_PASSWORD=abcd efgh\n"
    )
    s = load_secrets(env)
    s.require("anthropic_api_key", "wp_url", "wp_user", "wp_app_password")
    assert "sk-test" not in repr(s)


def test_secret_filter_masks():
    f = SecretFilter(["sk-geheim-123"])
    rec = logging.LogRecord("x", logging.INFO, "", 0, "sleutel=%s", ("sk-geheim-123",), None)
    f.filter(rec)
    assert "sk-geheim-123" not in rec.getMessage()
    assert "***" in rec.getMessage()
