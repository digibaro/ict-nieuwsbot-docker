"""Gedeelde fixtures. Blokkeert alle echte netwerkverkeer in tests."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def guard(*args, **kwargs):
        raise RuntimeError("Echte netwerkcall in test geblokkeerd")

    monkeypatch.setattr(socket.socket, "connect", guard)
    monkeypatch.setattr(socket, "create_connection", guard)
    monkeypatch.setattr(socket, "getaddrinfo", guard)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "WP_URL", "WP_USER", "WP_APP_PASSWORD"):
        # setenv eerst, zodat monkeypatch de oorspronkelijke staat herstelt,
        # ook als load_dotenv() de variabele tijdens de test zet.
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    """Kopie van de echte config in een tijdelijke map."""
    root = Path(__file__).parent.parent / "config"
    d = tmp_path / "config"
    d.mkdir()
    for name in ("config.yaml", "sources.yaml"):
        (d / name).write_text((root / name).read_text(encoding="utf-8"), encoding="utf-8")
    return d
