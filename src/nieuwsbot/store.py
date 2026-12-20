"""SQLite-opslag van verwerkte URL's en runs."""

from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

log = logging.getLogger(__name__)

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
    url          TEXT NOT NULL,
    frequency    TEXT NOT NULL,
    title        TEXT,
    run_id       INTEGER REFERENCES runs(id),
    processed_at TEXT NOT NULL,
    PRIMARY KEY (url, frequency)
);
"""

# Oude versie: één geheugen voor daily en weekly (url als primary key).
MIGRATE_V1 = """
ALTER TABLE processed_urls RENAME TO processed_urls_v1;
CREATE TABLE processed_urls (
    url          TEXT NOT NULL,
    frequency    TEXT NOT NULL,
    title        TEXT,
    run_id       INTEGER REFERENCES runs(id),
    processed_at TEXT NOT NULL,
    PRIMARY KEY (url, frequency)
);
INSERT OR IGNORE INTO processed_urls (url, frequency, title, run_id, processed_at)
    SELECT p.url, COALESCE(r.frequency, 'daily'), p.title, p.run_id, p.processed_at
    FROM processed_urls_v1 p LEFT JOIN runs r ON r.id = p.run_id;
DROP TABLE processed_urls_v1;
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self._migrate()
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def _migrate(self) -> None:
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(processed_urls)")]
        if cols and "frequency" not in cols:
            log.info("Database bijwerken: apart geheugen voor daily en weekly")
            self.conn.executescript("BEGIN;" + MIGRATE_V1 + "COMMIT;")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- runs ---------------------------------------------------------

    def start_run(self, frequency: str, dry_run: bool = False,
                  started_at: datetime | None = None) -> int:
        started = (started_at.astimezone(timezone.utc).isoformat(timespec="seconds")
                   if started_at else _now())
        cur = self.conn.execute(
            "INSERT INTO runs (started_at, frequency, dry_run) VALUES (?, ?, ?)",
            (started, frequency, int(dry_run)),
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

    def has_success_on(self, frequency: str, day: date) -> int | None:
        """Run-id van een geslaagde (niet-dry-run) run op deze lokale dag, anders None."""
        rows = self.conn.execute(
            "SELECT id, started_at FROM runs WHERE frequency=? AND status='success' "
            "AND dry_run=0 ORDER BY id DESC LIMIT 50",
            (frequency,),
        )
        for run_id, started in rows:
            if datetime.fromisoformat(started).astimezone().date() == day:
                return int(run_id)
        return None

    # --- urls ---------------------------------------------------------

    def reset(self, frequency: str | None = None) -> int:
        """Wis het geheugen van verwerkte URL's (één frequentie of alles)."""
        if frequency is None:
            cur = self.conn.execute("DELETE FROM processed_urls")
        else:
            cur = self.conn.execute("DELETE FROM processed_urls WHERE frequency=?", (frequency,))
        self.conn.commit()
        return cur.rowcount

    def prune(self, days: int) -> int:
        """Verwijder verwerkte URL's ouder dan `days` dagen."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        cur = self.conn.execute("DELETE FROM processed_urls WHERE processed_at < ?", (cutoff,))
        self.conn.commit()
        return cur.rowcount

    def known_urls(self, urls: Iterable[str], frequency: str) -> set[str]:
        """URL's die al in een bericht van deze frequentie (daily/weekly) stonden."""
        urls = list(urls)
        known: set[str] = set()
        for i in range(0, len(urls), 500):
            chunk = urls[i : i + 500]
            marks = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"SELECT url FROM processed_urls WHERE frequency = ? AND url IN ({marks})",
                [frequency, *chunk],
            )
            known.update(r[0] for r in rows)
        return known

    def mark_processed(self, items: Iterable[tuple[str, str]], run_id: int) -> None:
        """items: (url, titel)-paren; de frequentie komt van de run."""
        row = self.conn.execute("SELECT frequency FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"onbekende run {run_id}")
        now = _now()
        self.conn.executemany(
            "INSERT OR IGNORE INTO processed_urls (url, frequency, title, run_id, processed_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [(url, row[0], title, run_id, now) for url, title in items],
        )
        self.conn.commit()
