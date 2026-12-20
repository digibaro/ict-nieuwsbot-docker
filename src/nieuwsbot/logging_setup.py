"""Logging naar console en logs/, met maskering van geheimen."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


class SecretFilter(logging.Filter):
    """Vervangt bekende geheime waarden in logregels door ***."""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s and len(s) >= 4]

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secrets:
            return True
        msg = record.getMessage()
        masked = msg
        for s in self.secrets:
            masked = masked.replace(s, "***")
        if masked != msg:
            record.msg = masked
            record.args = None
        return True


def setup_logging(
    log_dir: Path, secrets: list[str] | None = None, level: int = logging.INFO
) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)

    secret_filter = SecretFilter(secrets or [])
    formatter = logging.Formatter(FORMAT)

    console = logging.StreamHandler()
    file_handler = RotatingFileHandler(
        log_dir / "nieuwsbot.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    for h in (console, file_handler):
        h.setFormatter(formatter)
        h.addFilter(secret_filter)
        root.addHandler(h)

    # httpx logt volledige URL's per request; beperken tot waarschuwingen.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
