"""Перевод вакансии целиком: словарь + машинный перевод + кеш в базе.

Заголовки и описания (descriptions = eager) переводятся пачками сразу после
парсинга, методом publish: он же соблюдает дневной лимит (daily_jobs) и
отмечает переведённые вакансии как готовые к показу в боте (jobs.ready_at).
В режиме lazy описание переводится при первом показе и остаётся в кеше.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, Mapping

from . import dictionary, protect
from ..directions import DIRECTIONS
from .gemini import DEFAULT_MODEL, GeminiClient, QuotaError, TranslationError
from .hangul import has_hangul

log = logging.getLogger(__name__)

LANG = "ru"
CACHE_VERSION = "3"        # поднять, если изменились правила перевода и кеш надо сбросить
BATCH_ITEMS = 20
BATCH_CHARS = 6000

__all__ = ["Translator", "TranslationError", "QuotaError", "build_translator", "text_key"]


def text_key(text: str) -> str:
    return hashlib.sha256(f"{CACHE_VERSION}\n{LANG}\n{text}".encode("utf-8")).hexdigest()[:32]


class Translator:
    def __init__(self, store, client=None, *, descriptions: str = "lazy") -> None:
        if descriptions not in ("lazy", "eager"):
            raise ValueError("descriptions: допустимо lazy или eager")
        self.store = store
        self.client = client
        self.descriptions = descriptions
        self.offline = False   # provider = none: публиковать без машинного перевода

    # ---------- машинный перевод с проверкой и кешем ----------

    def _machine(self, texts: list[str]) -> dict[str, tuple[str, str]]:
        """Перевести строки, которых нет в кеше. Возвращает {оригинал: (перевод, статус)}."""
        result: dict[str, tuple[str, str]] = {}
        todo = [t for t in dict.fromkeys(texts) if t and t.strip()]
        cached = self.store.get_translations([text_key(t) for t in todo])
        for t in todo:
            hit = cached.get(text_key(t))
            if hit:
                result[t] = hit
        todo = [t for t in todo if t not in result]
        if not todo or self.client is None:
            return result

        batch: list[str] = []
        size = 0
        for t in todo + [None]:
            if t is None or (batch and (len(batch) >= BATCH_ITEMS or size + len(t) > BATCH_CHARS)):
                result.update(self._machine_batch(batch))
                batch, size = [], 0
            if t is not None:
                batch.append(t)
                size += len(t)
        return result

    def _machine_batch(self, texts: list[str]) -> dict[str, tuple[str, str]]:
        guarded = [protect.protect(t) for t in texts]
        try:
            raw = self.client.translate([g.text for g in guarded])
        except QuotaError:
            raise
        except TranslationError as exc:
            if len(texts) == 1:
                raise
            log.warning("Пачка не переведена (%s), перевожу по одной строке", exc)
            raw = [None] * len(texts)
        out: dict[str, tuple[str, str]] = {}
        for text, g, tr in zip(texts, guarded, raw):
            clean, problems = _check(tr, g)
            if problems:
                # Вторая попытка, уже отдельным запросом.
                try:
                    clean2, problems2 = _check(self.client.translate([g.text])[0], g)
                except QuotaError:
                    raise
                except TranslationError as exc:
                    clean2, problems2 = "", [str(exc)]
                if not problems2 or not clean:
                    clean, problems = clean2, problems2
            if not clean.strip():
                log.warning("Не удалось перевести: %.40s… (%s)", text, "; ".join(problems))
                continue
            status = "ok" if not problems else "unverified"
            if problems:
                log.warning("Перевод не прошёл проверку чисел: %.40s… (%s)", text, "; ".join(problems))
            self.store.put_translation(text_key(text), clean.strip(), self.client.engine, status)
            out[text] = (clean.strip(), status)
        return out

    # ---------- что нужно перевести машиной ----------

    @staticmethod
    def _machine_fields(row: Mapping[str, Any], with_description: bool) -> list[str]:
        """Исходные строки вакансии, с которыми словарь не справляется."""
        texts = [row["title"]] if has_hangul(row["title"]) else []
        for name, fn in dictionary.FIELDS.items():
            value = row[name]
            if value and not _dict_field(name, row)[1]:
                texts.append(value)
        for t in json.loads(row["tags"] or "[]"):
            if not dictionary.tag(t)[1]:
                texts.append(t)
        if with_description and has_hangul(row["description"]):
            texts.append(row["description"])
        return texts

    def translate_pending(self, limit: int | None = None, *, descriptions: bool | None = None) -> dict[str, int]:
        """Перевести всё, чего ещё нет в кеше (заголовки и то, что не взял словарь)."""
        if descriptions is None:
            descriptions = self.descriptions == "eager"
        stats = {"jobs": 0, "texts": 0, "translated": 0, "unverified": 0}
        if self.client is None:
            return stats
        texts: list[str] = []
        for row in self.store.latest(limit or 1_000_000):
            fields = self._machine_fields(row, descriptions)
            missing = self.store.missing_translations({text_key(t): t for t in fields})
            if missing:
                stats["jobs"] += 1
                texts.extend(missing)
        texts = list(dict.fromkeys(texts))
        stats["texts"] = len(texts)
        try:
            self._machine(texts)
        finally:
            fresh = self.store.get_translations([text_key(t) for t in texts])
            stats["translated"] = len(fresh)
            stats["unverified"] = sum(1 for _, status in fresh.values() if status != "ok")
        return stats

    # ---------- публикация в боте с дневным лимитом ----------

    def is_translated(self, row: Mapping[str, Any], with_description: bool | None = None) -> bool:
        """Всё, что нужно для показа в боте, уже есть в кеше переводов."""
        if self.offline:
            return True
        if with_description is None:
            with_description = self.descriptions == "eager"
        fields = self._machine_fields(row, with_description)
        return not self.store.missing_translations({text_key(t): t for t in fields})

    def publish(self, daily_limit: int = 0, *, fresh_days: int | None = None,
                descriptions: bool | None = None, now: datetime | None = None) -> dict[str, int]:
        """Перевести самые свежие неопубликованные вакансии и открыть их в боте.

        daily_limit — сколько вакансий в сутки (по часам этого компьютера) можно
        опубликовать, 0 — без ограничения. Сверх лимита вакансии не переводятся
        и не тратят запросы; на следующий день снова берутся самые свежие.
        """
        if descriptions is None:
            descriptions = self.descriptions == "eager"
        stats = {"published": 0, "texts": 0, "translated": 0, "waiting": 0, "over_limit": 0}
        if getattr(self.store, "ready_backfill", False):
            # Первое обновление: всё, что было переведено раньше, сразу видно в боте
            # и в дневной лимит не входит.
            old = [r["id"] for r in self.store.not_ready() if self.is_translated(r, descriptions)]
            self.store.set_ready_as_first_seen(old)
            self.store.ready_backfill = False
        rows = self.store.not_ready(fresh_days)
        if daily_limit > 0:
            budget = max(0, daily_limit - self.store.count_ready_since(_local_midnight_utc(now)))
            stats["over_limit"] = max(0, len(rows) - budget)
            rows = rows[:budget]
        if not rows:
            return stats
        if self.client is None and not self.offline:
            stats["waiting"] = len(rows)
            return stats
        texts: list[str] = []
        for row in rows:
            fields = self._machine_fields(row, descriptions) if not self.offline else []
            texts.extend(self.store.missing_translations({text_key(t): t for t in fields}))
        texts = list(dict.fromkeys(texts))
        stats["texts"] = len(texts)
        try:
            if texts:
                self._machine(texts)
        finally:
            if texts:
                fresh = self.store.get_translations([text_key(t) for t in texts])
                stats["translated"] = len(fresh)
            ready = [r["id"] for r in rows if self.is_translated(r, descriptions)]
            self.store.set_ready(ready)
            stats["published"] = len(ready)
            stats["waiting"] = len(rows) - len(ready)
        return stats

    # ---------- вакансия по-русски ----------

    def job_ru(self, row: Mapping[str, Any], *, with_description: bool = False,
               allow_machine: bool = True) -> dict[str, Any]:
        """Русская версия вакансии.

        with_description=True переводит и описание (лениво: при первом вызове идёт
        запрос к переводчику, дальше берётся из кеша). Если переводчик не настроен
        или лимит исчерпан, поля остаются на корейском и перечислены в `untranslated`.
        """
        need = self._machine_fields(row, with_description)
        mt: dict[str, tuple[str, str]] = {}
        error = None
        try:
            mt = self._machine(need) if allow_machine else self._cached(need)
        except TranslationError as exc:
            error = str(exc)
            mt = self._cached(need)

        untranslated: list[str] = []
        unverified: list[str] = []

        def machine(name: str, source: str, fallback: str) -> str:
            hit = mt.get(source)
            if not hit:
                untranslated.append(name)
                return fallback
            if hit[1] != "ok":
                unverified.append(name)
            return hit[0]

        out: dict[str, Any] = {"source": row["source"], "source_id": row["source_id"], "url": row["url"]}
        keys = row.keys() if hasattr(row, "keys") else ()
        out["direction"] = DIRECTIONS.get(row["direction"] or "", "") if "direction" in keys else ""
        out["direction2"] = DIRECTIONS.get(row["direction2"] or "", "") if "direction2" in keys else ""
        out["title"] = machine("title", row["title"], row["title"]) if has_hangul(row["title"]) else row["title"]
        for name in dictionary.FIELDS:
            value = row[name]
            ru, complete = _dict_field(name, row)
            out[name] = ru if (complete or not value) else machine(name, value, ru)
        tags_ru: list[str] = []
        for t in json.loads(row["tags"] or "[]"):
            ru, complete = dictionary.tag(t)
            ru = ru if complete else machine("tags", t, ru)
            if ru not in tags_ru:
                tags_ru.append(ru)
        out["tags"] = tags_ru
        out["description"] = None
        if with_description:
            desc = row["description"] or ""
            out["description"] = machine("description", desc, desc) if has_hangul(desc) else desc
        out["untranslated"] = list(dict.fromkeys(untranslated))
        out["unverified"] = list(dict.fromkeys(unverified))
        out["error"] = error
        return out

    def _cached(self, texts: list[str]) -> dict[str, tuple[str, str]]:
        cached = self.store.get_translations([text_key(t) for t in texts])
        return {t: cached[text_key(t)] for t in texts if text_key(t) in cached}


def _local_midnight_utc(now: datetime | None = None) -> str:
    """Начало сегодняшних суток по часам компьютера, в UTC (как ready_at в базе)."""
    local = (now or datetime.now()).astimezone()
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc).isoformat(timespec="seconds")


def _check(translated: str | None, guarded: protect.Protected) -> tuple[str, list[str]]:
    """Проверка перевода: числа на месте, нет корейского, строки не склеены."""
    if not translated:
        return "", ["нет ответа"]
    clean, problems = protect.restore(translated, guarded.segments)
    src_lines = sum(1 for ln in guarded.text.splitlines() if ln.strip())
    out_lines = sum(1 for ln in clean.splitlines() if ln.strip())
    if src_lines >= 3 and out_lines < src_lines * 0.6:
        problems.append(f"склеены строки: {out_lines} вместо {src_lines}")
    return clean, problems


def _dict_field(name: str, row: Mapping[str, Any]) -> tuple[str, bool]:
    if name == "pay":
        return dictionary.pay(row["pay"], row["pay_amount"], row["pay_unit"])
    return dictionary.FIELDS[name](row[name])


def build_translator(store, settings: Mapping[str, str]) -> Translator:
    """Собрать переводчик по настройкам (см. config.py)."""
    client = None
    provider = (settings.get("provider") or "gemini").lower()
    key = settings.get("gemini_api_key") or ""
    if provider == "gemini" and key:
        client = GeminiClient(key, settings.get("gemini_model") or DEFAULT_MODEL,
                              min_interval=float(settings.get("min_interval") or 4.5))
    translator = Translator(store, client, descriptions=(settings.get("descriptions") or "eager").lower())
    translator.offline = provider == "none"
    return translator
