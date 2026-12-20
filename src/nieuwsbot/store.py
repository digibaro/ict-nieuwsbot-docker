"""SQLite-opslag van verwerkte URL's en runs."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    frequency    TEXT NOT NULL,
    dry_run      INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'running',
    item_count   INTEGER,
    wp_post_id   INTEGER,
    error        TEXT
);
CREATE TABLE IF NOT EXISTS processed_urls (
    url          TEXT PRIMARY KEY,
    title        TEXT,
    run_id       INTEGER REFERENCES runs(id),
    processed_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- runs ---------------------------------------------------------

    def start_run(self, frequency: str, dry_run: bool = False) -> int:
        cur = self.conn.execute(
            "INSERT INTO runs (started_at, frequency, dry_run) VALUES (?, ?, ?)",
            (_now(), frequency, int(dry_run)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        status: str,
        item_count: int | None = None,
        wp_post_id: int | None = None,
        error: str | None = None,
    ) -> None:
        self.conn.execute(
            "UPDATE runs SET finished_at=?, status=?, item_count=?, wp_post_id=?, error=? "
            "WHERE id=?",
            (_now(), status, item_count, wp_post_id, error, run_id),
        )
        self.conn.commit()

    def get_run(self, run_id: int) -> dict | None:
        self.conn.row_factory = sqlite3.Row
        try:
            row = self.conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        finally:
            self.conn.row_factory = None
        return dict(row) if row else None

    # --- urls ---------------------------------------------------------

    def known_urls(self, urls: Iterable[str]) -> set[str]:
        urls = list(urls)
        known: set[str] = set()
        for i in range(0, len(urls), 500):
            chunk = urls[i : i + 500]
            marks = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"SELECT url FROM processed_urls WHERE url IN ({marks})", chunk
            )
            known.update(r[0] for r in rows)
        return known

    def mark_processed(self, items: Iterable[tuple[str, str]], run_id: int) -> None:
        """items: (url, titel)-paren."""
        now = _now()
        self.conn.executemany(
            "INSERT OR IGNORE INTO processed_urls (url, title, run_id, processed_at) "
            "VALUES (?, ?, ?, ?)",
            [(url, title, run_id, now) for url, title in items],
        )
        self.conn.commit()
