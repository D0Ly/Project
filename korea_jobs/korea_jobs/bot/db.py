"""Данные бота в той же базе SQLite: подписки и поиск вакансий по фильтру."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from .. import regions
from ..directions import DIRECTIONS
from ..storage import JobStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_subscriptions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL,
    region     TEXT NOT NULL DEFAULT '',   -- ключ региона из regions.canonical («경기») или '' — вся Корея
    city       TEXT NOT NULL DEFAULT '',   -- ключ города («안산») или '' — весь регион
    direction  TEXT NOT NULL DEFAULT '',   -- код направления или '' — все
    cursor     TEXT,                       -- ready_at последней уже отправленной вакансии
    created_at TEXT NOT NULL,
    UNIQUE (chat_id, region, city, direction)
);
CREATE TABLE IF NOT EXISTS bot_users (
    chat_id       INTEGER PRIMARY KEY,
    name          TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL
);
"""

MAX_SUBSCRIPTIONS = 10


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Filter:
    region: str = ""      # ключ региона или ""
    city: str = ""        # ключ города или ""
    direction: str = ""   # код направления или ""


class BotStore:
    def __init__(self, store: JobStore, fresh_days: int = 14) -> None:
        self.store = store
        self.conn: sqlite3.Connection = store.conn
        self.fresh_days = fresh_days
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---------- места и фильтры ----------

    @property
    def visible(self) -> dict:
        """Условия, при которых вакансия видна в боте."""
        return {"ready": True, "fresh_days": self.fresh_days}

    def places(self):
        return regions.places(self.store, **self.visible)

    def variants(self, f: Filter) -> list[tuple[str, str | None]] | None:
        """Все написания места из фильтра, как они записаны в базе; None — вся Корея."""
        if not f.region:
            return None
        region_places, city_places = regions.places(self.store)
        place = city_places.get((f.region, f.city)) if f.city else region_places.get(f.region)
        return list(place.variants) if place else []

    def label(self, f: Filter) -> str:
        if f.region:
            region_places, city_places = regions.places(self.store)
            place = city_places.get((f.region, f.city)) if f.city else region_places.get(f.region)
            if place:
                where = ", ".join(filter(None, [place.region, place.city]))
            else:
                where = ", ".join(filter(None, regions.names(f.region, f.city or None)))
        else:
            where = "Вся Корея"
        return f"{where} · {DIRECTIONS.get(f.direction, 'все направления')}"

    def jobs(self, f: Filter, limit: int, offset: int = 0, ready_after: str | None = None):
        return self.store.latest(limit, f.direction or None, self.variants(f), offset=offset,
                                 ready_after=ready_after, **self.visible)

    def count(self, f: Filter, ready_after: str | None = None) -> int:
        return self.store.count_where(f.direction or None, self.variants(f),
                                      ready_after=ready_after, **self.visible)

    def direction_counts(self, f: Filter) -> dict[str, int]:
        return self.store.direction_counts_any(self.variants(f), **self.visible)

    # ---------- подписки ----------

    def subscribe(self, chat_id: int, f: Filter) -> str:
        """'added', 'exists' или 'limit'."""
        if self.conn.execute(
                "SELECT 1 FROM bot_subscriptions WHERE chat_id = ? AND region = ? AND city = ? AND direction = ?",
                (chat_id, f.region, f.city, f.direction)).fetchone():
            return "exists"
        if len(self.subscriptions(chat_id)) >= MAX_SUBSCRIPTIONS:
            return "limit"
        # Присылать будем только то, что появится после подписки.
        cursor = self.store.max_ready_at(f.direction or None, self.variants(f), ready=True) or _now()
        self.conn.execute(
            "INSERT INTO bot_subscriptions (chat_id, region, city, direction, cursor, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)", (chat_id, f.region, f.city, f.direction, cursor, _now()))
        self.conn.commit()
        return "added"

    def subscriptions(self, chat_id: int | None = None) -> list[sqlite3.Row]:
        if chat_id is None:
            return self.conn.execute("SELECT * FROM bot_subscriptions ORDER BY id").fetchall()
        return self.conn.execute(
            "SELECT * FROM bot_subscriptions WHERE chat_id = ? ORDER BY id", (chat_id,)).fetchall()

    def unsubscribe(self, chat_id: int, sub_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM bot_subscriptions WHERE chat_id = ? AND id = ?", (chat_id, sub_id))
        self.conn.commit()
        return cur.rowcount > 0

    def drop_chat(self, chat_id: int) -> None:
        """Пользователь заблокировал бота: подписки больше не нужны."""
        self.conn.execute("DELETE FROM bot_subscriptions WHERE chat_id = ?", (chat_id,))
        self.conn.commit()

    def move_cursor(self, sub_id: int, cursor: str) -> None:
        self.conn.execute("UPDATE bot_subscriptions SET cursor = ? WHERE id = ?", (cursor, sub_id))
        self.conn.commit()

    def new_for(self, sub: sqlite3.Row, limit: int) -> tuple[list[sqlite3.Row], int, str | None]:
        """Новые вакансии для подписки: (первые limit, сколько всего, новая отметка)."""
        f = filter_of(sub)
        rows = self.jobs(f, limit, ready_after=sub["cursor"])
        if not rows:
            return [], 0, None
        total = self.count(f, ready_after=sub["cursor"])
        cursor = self.store.max_ready_at(f.direction or None, self.variants(f), ready=True,
                                         ready_after=sub["cursor"])
        return rows, total, cursor

    # ---------- пользователи ----------

    def seen_user(self, chat_id: int, name: str | None) -> None:
        now = _now()
        self.conn.execute(
            "INSERT INTO bot_users (chat_id, name, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (chat_id) DO UPDATE SET name = excluded.name, last_seen_at = excluded.last_seen_at",
            (chat_id, name, now, now))
        self.conn.commit()

    def user_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM bot_users").fetchone()[0]


def filter_of(sub: sqlite3.Row) -> Filter:
    return Filter(sub["region"], sub["city"], sub["direction"])
