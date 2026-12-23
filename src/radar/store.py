"""SQLite storage. One process, one user: a file on a volume is enough."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from radar.models import Alert, Item

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (item_id TEXT PRIMARY KEY, seen_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY,
    item_id TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    headline TEXT NOT NULL,
    summary TEXT NOT NULL,
    why_it_matters TEXT NOT NULL,
    score INTEGER NOT NULL,
    trace_id TEXT,
    created_at TEXT NOT NULL,
    delivered_at TEXT,
    feedback INTEGER
);
CREATE TABLE IF NOT EXISTS usage (day TEXT PRIMARY KEY, tokens INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def unseen(self, items: list[Item]) -> list[Item]:
        seen = {row["item_id"] for row in self.db.execute("SELECT item_id FROM seen")}
        return [item for item in items if item.id not in seen]

    def commit_cycle(
        self, reviewed: list[Item], alerts: list[tuple[Alert, Item]], trace_id: str | None
    ) -> None:
        """Save reviewed items and queued alerts together, so a crash can't lose an alert."""
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO seen VALUES (?, ?)", [(i.id, _now()) for i in reviewed]
            )
            self.db.executemany(
                """INSERT OR IGNORE INTO alerts
                   (item_id, source, url, headline, summary, why_it_matters, score,
                    trace_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        i.id,
                        i.source,
                        i.url,
                        a.headline,
                        a.summary,
                        a.why_it_matters,
                        a.score,
                        trace_id,
                        _now(),
                    )
                    for a, i in alerts
                ],
            )

    def undelivered(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM alerts WHERE delivered_at IS NULL ORDER BY score DESC"
        ).fetchall()

    def mark_delivered(self, alert_id: int) -> None:
        with self.db:
            self.db.execute("UPDATE alerts SET delivered_at = ? WHERE id = ?", (_now(), alert_id))

    def alerts_today(self) -> int:
        return self.db.execute(
            "SELECT COUNT(*) FROM alerts WHERE substr(created_at, 1, 10) = ?", (_today(),)
        ).fetchone()[0]

    def recent_alerts(self, limit: int = 30) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def set_feedback(self, alert_id: int, useful: bool) -> sqlite3.Row | None:
        with self.db:
            self.db.execute("UPDATE alerts SET feedback = ? WHERE id = ?", (int(useful), alert_id))
        return self.db.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()

    def add_tokens(self, tokens: int) -> None:
        with self.db:
            self.db.execute(
                """INSERT INTO usage VALUES (?, ?)
                   ON CONFLICT (day) DO UPDATE SET tokens = tokens + excluded.tokens""",
                (_today(), tokens),
            )

    def tokens_today(self) -> int:
        row = self.db.execute("SELECT tokens FROM usage WHERE day = ?", (_today(),)).fetchone()
        return row["tokens"] if row else 0

    def get(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", (key, value))

    def stats(self) -> dict[str, int]:
        row = self.db.execute(
            """SELECT (SELECT COUNT(*) FROM seen) AS reviewed,
                      COUNT(*) AS alerts,
                      COALESCE(SUM(feedback = 1), 0) AS useful,
                      COALESCE(SUM(feedback = 0), 0) AS not_useful
               FROM alerts"""
        ).fetchone()
        return {**dict(row), "tokens_today": self.tokens_today()}
