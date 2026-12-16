"""Хранилище вакансий в SQLite. Дубли отсекаются по (source, source_id)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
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

-- Кеш машинных переводов. Ключ — хеш исходного текста, поэтому перевод
-- сам перестаёт подходить, если объявление изменилось, и повторно
-- размещённые объявления с тем же текстом не переводятся заново.
CREATE TABLE IF NOT EXISTS translations (
    src_hash   TEXT PRIMARY KEY,
    text       TEXT NOT NULL,
    engine     TEXT NOT NULL,              -- например gemini:gemini-3.5-flash-lite
    status     TEXT NOT NULL DEFAULT 'ok', -- ok | unverified (не прошёл проверку чисел)
    created_at TEXT NOT NULL
);
"""

COLUMNS = [
    "source", "source_id", "url", "title", "region", "region1", "region2",
    "category", "pay", "pay_amount", "pay_unit", "company", "work_hours",
    "pay_day", "location", "experience", "gender", "age", "tags",
    "description", "posted_at", "valid_through", "extra",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ago(**delta) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat(timespec="seconds")


class JobStore:
    def __init__(self, path: str | Path) -> None:
        # Базу одновременно открывают парсер (по расписанию) и бот: ждём, а не падаем.
        self.conn = sqlite3.connect(str(path), timeout=60)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        # Поля, добавленные после этапа 1: дописываем в уже существующую базу.
        have = {r["name"] for r in self.conn.execute("PRAGMA table_info(jobs)")}
        for column in ("direction", "direction2", "direction_source"):
            if column not in have:
                self.conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
        # ready_at — когда вакансия переведена и попала в бота. Уже переведённые
        # до этого обновления вакансии отметит Translator.publish (ready_backfill).
        self.ready_backfill = "ready_at" not in have
        if self.ready_backfill:
            self.conn.execute("ALTER TABLE jobs ADD COLUMN ready_at TEXT")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_direction ON jobs (direction)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_ready ON jobs (ready_at)")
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

    @staticmethod
    def _filter(direction: str | None = None, places: list[tuple[str, str | None]] | None = None,
                *, ready: bool = False, fresh_days: int | None = None,
                ready_after: str | None = None) -> tuple[str, list]:
        where: list[str] = []
        args: list = []
        if direction:
            where.append("(direction = ? OR direction2 = ?)")
            args += [direction, direction]
        if places is not None:
            parts = []
            for region1, region2 in places:
                if region2:
                    parts.append("(region1 = ? AND region2 = ?)")
                    args += [region1, region2]
                else:
                    parts.append("region1 = ?")
                    args.append(region1)
            where.append("(" + " OR ".join(parts) + ")" if parts else "0")
        if ready:
            where.append("ready_at IS NOT NULL")
        if ready_after:
            where.append("ready_at > ?")
            args.append(ready_after)
        if fresh_days:
            where.append("last_seen_at >= ?")
            args.append(_ago(days=fresh_days))
        return ("WHERE " + " AND ".join(where)) if where else "", args

    def latest(self, limit: int = 10, direction: str | None = None,
               places: list[tuple[str, str | None]] | None = None, *, offset: int = 0,
               ready: bool = False, fresh_days: int | None = None,
               ready_after: str | None = None) -> list[sqlite3.Row]:
        """Последние вакансии.

        direction — код направления (основного или второго);
        places — список (region1, region2 или None): вакансии из любого из этих мест;
        ready — только переведённые (те, что показывает бот);
        fresh_days — только те, что парсер видел на сайте за последние N дней;
        ready_after — только ставшие готовыми позже этой отметки (для подписок).
        """
        clause, args = self._filter(direction, places, ready=ready, fresh_days=fresh_days,
                                    ready_after=ready_after)
        return self.conn.execute(
            f"SELECT * FROM jobs {clause} ORDER BY first_seen_at DESC, id DESC LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()

    def count_where(self, direction: str | None = None,
                    places: list[tuple[str, str | None]] | None = None, **kw) -> int:
        clause, args = self._filter(direction, places, **kw)
        return self.conn.execute(f"SELECT COUNT(*) FROM jobs {clause}", args).fetchone()[0]

    def max_ready_at(self, direction: str | None = None,
                     places: list[tuple[str, str | None]] | None = None, **kw) -> str | None:
        clause, args = self._filter(direction, places, **kw)
        return self.conn.execute(f"SELECT MAX(ready_at) FROM jobs {clause}", args).fetchone()[0]

    def region_counts(self, **kw) -> list[tuple[str | None, str | None, int]]:
        clause, args = self._filter(**kw)
        return [tuple(r) for r in self.conn.execute(
            f"SELECT region1, region2, COUNT(*) FROM jobs {clause} GROUP BY region1, region2 ORDER BY 3 DESC",
            args)]

    # ---------- готовность к показу в боте ----------

    def not_ready(self, fresh_days: int | None = None) -> list[sqlite3.Row]:
        """Ещё не опубликованные в боте вакансии, свежие первыми."""
        clause, args = self._filter(fresh_days=fresh_days)
        clause = (clause + " AND" if clause else "WHERE") + " ready_at IS NULL"
        return self.conn.execute(
            f"SELECT * FROM jobs {clause} ORDER BY first_seen_at DESC, id DESC", args).fetchall()

    def set_ready(self, job_ids: list[int], stamp: str | None = None) -> None:
        # С микросекундами: подписки сравнивают ready_at строго «больше», а публикации
        # могут идти чаще раза в секунду.
        stamp = stamp or datetime.now(timezone.utc).isoformat(timespec="microseconds")
        self.conn.executemany("UPDATE jobs SET ready_at = ? WHERE id = ?", [(stamp, i) for i in job_ids])
        self.conn.commit()

    def set_ready_as_first_seen(self, job_ids: list[int]) -> None:
        self.conn.executemany("UPDATE jobs SET ready_at = first_seen_at WHERE id = ?", [(i,) for i in job_ids])
        self.conn.commit()

    def count_ready_since(self, since_utc: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM jobs WHERE ready_at >= ?", (since_utc,)).fetchone()[0]

    def get_by_id(self, job_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

    # ---------- направления работ ----------

    def set_direction(self, job_id: int, direction: str, direction2: str | None, source: str) -> None:
        self.conn.execute(
            "UPDATE jobs SET direction = ?, direction2 = ?, direction_source = ? WHERE id = ?",
            (direction, direction2, source, job_id),
        )
        self.conn.commit()

    def jobs_for_direction(self, all_rows: bool = False) -> list[sqlite3.Row]:
        where = "" if all_rows else "WHERE direction IS NULL"
        return self.conn.execute(f"SELECT * FROM jobs {where}").fetchall()

    def jobs_by_direction_source(self, source: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM jobs WHERE direction_source = ?", (source,)).fetchall()

    def direction_counts(self) -> dict[str, int]:
        return {r[0] or "": r[1] for r in self.conn.execute(
            "SELECT direction, COUNT(*) FROM jobs GROUP BY direction")}

    def direction_counts_any(self, places: list[tuple[str, str | None]] | None = None, **kw) -> dict[str, int]:
        """{код: число} по основному и второму направлению (для кнопок бота)."""
        clause, args = self._filter(None, places, **kw)
        out: dict[str, int] = {}
        for column in ("direction", "direction2"):
            for code, n in self.conn.execute(
                    f"SELECT {column}, COUNT(*) FROM jobs {clause} GROUP BY {column}", args):
                if code:
                    out[code] = out.get(code, 0) + n
        return out

    def get(self, source: str, source_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM jobs WHERE source = ? AND source_id = ?", (source, str(source_id))
        ).fetchone()

    # ---------- кеш переводов ----------

    def get_translations(self, hashes: list[str]) -> dict[str, tuple[str, str]]:
        """{хеш: (перевод, статус)} для тех хешей, что есть в кеше."""
        out: dict[str, tuple[str, str]] = {}
        hashes = list(dict.fromkeys(hashes))
        for i in range(0, len(hashes), 500):
            chunk = hashes[i:i + 500]
            marks = ", ".join("?" * len(chunk))
            for row in self.conn.execute(
                f"SELECT src_hash, text, status FROM translations WHERE src_hash IN ({marks})", chunk
            ):
                out[row["src_hash"]] = (row["text"], row["status"])
        return out

    def missing_translations(self, by_hash: dict[str, str]) -> list[str]:
        """Из {хеш: текст} вернуть тексты, которых в кеше ещё нет."""
        have = self.get_translations(list(by_hash))
        return [text for h, text in by_hash.items() if h not in have]

    def put_translation(self, src_hash: str, text: str, engine: str, status: str = "ok") -> None:
        self.conn.execute(
            "INSERT INTO translations (src_hash, text, engine, status, created_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (src_hash) DO UPDATE SET text = excluded.text, engine = excluded.engine, "
            "status = excluded.status, created_at = excluded.created_at",
            (src_hash, text, engine, status, _now()),
        )
        self.conn.commit()

    def count_translations(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM translations").fetchone()[0]
