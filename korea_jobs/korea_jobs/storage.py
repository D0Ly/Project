"""Хранилище вакансий в SQLite. Дубли отсекаются по (source, source_id)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .models import Job

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source        TEXT NOT NULL,
    source_id     TEXT NOT NULL,
    url           TEXT NOT NULL,
    title         TEXT NOT NULL,
    region        TEXT,
    region1       TEXT,
    region2       TEXT,
    category      TEXT,
    pay           TEXT,
    pay_amount    INTEGER,
    pay_unit      TEXT,
    company       TEXT,
    work_hours    TEXT,
    pay_day       TEXT,
    location      TEXT,
    experience    TEXT,
    gender        TEXT,
    age           TEXT,
    tags          TEXT NOT NULL DEFAULT '[]',   -- JSON-массив
    description   TEXT NOT NULL DEFAULT '',
    posted_at     TEXT,
    valid_through TEXT,
    extra         TEXT NOT NULL DEFAULT '{}',   -- JSON-объект
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    UNIQUE (source, source_id)
);
CREATE INDEX IF NOT EXISTS idx_jobs_first_seen ON jobs (first_seen_at);
CREATE INDEX IF NOT EXISTS idx_jobs_region ON jobs (region1, region2);
CREATE INDEX IF NOT EXISTS idx_jobs_category ON jobs (category);
"""

COLUMNS = [
    "source", "source_id", "url", "title", "region", "region1", "region2",
    "category", "pay", "pay_amount", "pay_unit", "company", "work_hours",
    "pay_day", "location", "experience", "gender", "age", "tags",
    "description", "posted_at", "valid_through", "extra",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobStore:
    def __init__(self, path: str | Path) -> None:
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def exists(self, source: str, source_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM jobs WHERE source = ? AND source_id = ?", (source, source_id)
        ).fetchone()
        return row is not None

    def touch(self, source: str, source_id: str) -> None:
        """Отметить, что уже известная вакансия всё ещё висит в списке."""
        self.conn.execute(
            "UPDATE jobs SET last_seen_at = ? WHERE source = ? AND source_id = ?",
            (_now(), source, source_id),
        )
        self.conn.commit()

    def save(self, job: Job) -> bool:
        """Сохранить вакансию. Возвращает True, если она новая."""
        row = {c: getattr(job, c) for c in COLUMNS}
        row["tags"] = json.dumps(job.tags, ensure_ascii=False)
        row["extra"] = json.dumps(job.extra, ensure_ascii=False)
        now = _now()
        is_new = not self.exists(job.source, job.source_id)
        updates = ", ".join(
            f"{c} = excluded.{c}" for c in COLUMNS if c not in ("source", "source_id")
        )
        self.conn.execute(
            f"INSERT INTO jobs ({', '.join(COLUMNS)}, first_seen_at, last_seen_at) "
            f"VALUES ({', '.join(':' + c for c in COLUMNS)}, :now, :now) "
            f"ON CONFLICT (source, source_id) DO UPDATE SET {updates}, "
            f"last_seen_at = excluded.last_seen_at",
            {**row, "now": now},
        )
        self.conn.commit()
        return is_new

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

    def latest(self, limit: int = 10) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM jobs ORDER BY first_seen_at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
