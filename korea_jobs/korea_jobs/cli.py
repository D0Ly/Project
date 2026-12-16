"""Запуск: python -m korea_jobs --pages 3 --city1 경기 --cate1 생산직"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from . import directions, regions
from .config import load_settings
from .http import PoliteSession
from .sources import k114114
from .storage import JobStore
from .translate import Translator, TranslationError, build_translator

log = logging.getLogger("korea_jobs")


def crawl(store: JobStore, http: PoliteSession, *, pages: int, start_page: int = 1,
          max_jobs: int | None = None, refresh: bool = False,
          translator: Translator | None = None, daily_limit: int = 0,
          fresh_days: int | None = None, **filters: str) -> dict[str, int]:
    stats = {"pages": 0, "seen": 0, "new": 0, "updated": 0, "skipped": 0, "errors": 0}
    publish = {"daily_limit": daily_limit, "fresh_days": fresh_days}
    _crawl(store, http, stats, pages=pages, start_page=start_page,
           max_jobs=max_jobs, refresh=refresh, translator=translator, publish=publish, **filters)
    translate_new(translator, **publish)
    return stats


def translate_new(translator: Translator | None, *, daily_limit: int = 0,
                  fresh_days: int | None = None) -> dict[str, int] | None:
    """Перевести новые вакансии (в пределах дневного лимита) и открыть их в боте."""
    if translator is None:
        return None
    try:
        stats = translator.publish(daily_limit, fresh_days=fresh_days)
    except TranslationError as exc:
        # Лимит или сеть: вакансии уже сохранены, перевод доделается при следующем запуске.
        log.warning("Перевод отложен: %s", exc)
        translator.client = None
        return None
    if stats["texts"]:
        log.info("Переведено строк: %d из %d", stats["translated"], stats["texts"])
    if stats["published"]:
        log.info("Опубликовано в боте: %d", stats["published"])
    if stats["over_limit"]:
        log.info("Дневной лимит (%d) исчерпан, ждут завтра: %d", daily_limit, stats["over_limit"])
    if translator.client is None:
        return stats
    try:
        asked = directions.classify_pending(translator.store, translator.client)
        if asked:
            log.info("Направление уточнено через Gemini: %d", asked)
    except TranslationError as exc:
        log.warning("Направления уточню позже: %s", exc)
    return stats


def _crawl(store: JobStore, http: PoliteSession, stats: dict[str, int], *, pages: int,
           start_page: int, max_jobs: int | None, refresh: bool,
           translator: Translator | None, publish: dict | None = None,
           **filters: str) -> dict[str, int]:
    for page in range(start_page, start_page + pages):
        if page > start_page:
            translate_new(translator, **(publish or {}))  # предыдущая страница пачками
        url = k114114.list_url(page=page, **filters)
        items = k114114.parse_list(http.get_text(url))
        stats["pages"] += 1
        log.info("Страница %d: %d вакансий", page, len(items))
        if not items:
            break
        for item in items:
            stats["seen"] += 1
            if not refresh and store.exists(k114114.SOURCE, item.source_id):
                store.touch(k114114.SOURCE, item.source_id)
                stats["skipped"] += 1
                continue
            try:
                job = k114114.parse_view(http.get_text(item.url), item.source_id, item)
                if not job.title:
                    raise ValueError("пустой заголовок, вёрстка карточки изменилась?")
            except Exception as exc:  # одна битая карточка не должна ронять весь обход
                stats["errors"] += 1
                log.error("Вакансия %s: %s", item.source_id, exc)
                continue
            is_new = store.save(job)
            saved = store.get(job.source, job.source_id)
            main, second = directions.classify_row(saved)
            store.set_direction(saved["id"], main or "other", second, "rules" if main else "default")
            if is_new:
                stats["new"] += 1
                log.info("+ %s | %s | %s | %s", job.source_id, job.region, job.pay, job.title)
            else:
                stats["updated"] += 1
            if max_jobs and stats["new"] + stats["updated"] >= max_jobs:
                return stats
    return stats


def setup_logging(path: str | None = None, *, verbose: bool = False) -> None:
    """Журнал в консоль и, если задан path, в файл (не больше 3 файлов по 2 МБ)."""
    from logging.handlers import RotatingFileHandler
    from pathlib import Path

    handlers: list[logging.Handler] = []
    if sys.stderr is not None:          # pythonw.exe запускается без консоли
        handlers.append(logging.StreamHandler())
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(path, maxBytes=2_000_000, backupCount=2, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers or None,
                        format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S" if path else "%H:%M:%S", force=True)


def _line(label: str, value: str | None) -> str:
    return f"{label:<10}{value or '-'}"


def print_job(row, ru: dict, *, original: bool = False) -> None:
    print("=" * 70)
    print(ru["title"])
    if original and ru["title"] != row["title"]:
        print(row["title"])
    print(_line("Раздел:", " / ".join(filter(None, [ru["direction"], ru["direction2"]]))))
    print(_line("Регион:", ru["region"]) + f"    Отрасль: {ru['category'] or '-'}")
    print(_line("Оплата:", ru["pay"]) + f"    Часы: {ru['work_hours'] or '-'}")
    print(_line("Компания:", row["company"]))
    reqs = [f"{name}: {ru[key]}" for name, key in
            (("опыт", "experience"), ("пол", "gender"), ("возраст", "age")) if ru[key]]
    print(_line("Условия:", "; ".join(reqs)))
    print(_line("Теги:", ", ".join(ru["tags"])))
    print(_line("Дата:", row["posted_at"]))
    print(_line("Ссылка:", row["url"]))
    if ru["description"] is not None:
        print("-" * 70)
        print(ru["description"])
        if original and ru["description"] != row["description"]:
            print("-" * 70)
            print(row["description"])
    if ru["unverified"]:
        print("! Перевод не прошёл проверку чисел, сверьтесь с оригиналом по ссылке.")
    if ru["error"]:
        print(f"! {ru['error']}")
    elif ru["description"] is not None and ru["untranslated"]:
        print("! Часть текста осталась на корейском: переводчик не настроен (см. settings.example.ini).")


def show_directions(store: JobStore) -> None:
    counts = store.direction_counts()
    for code, ru in directions.DIRECTIONS.items():
        print(f"{ru:<22}{counts.get(code, 0):>5}   {directions.DESCRIPTIONS[code]}")
    print(f"{'Всего':<22}{store.count():>5}")


def show_regions(store: JobStore) -> None:
    for region, total, cities in regions.summary(store):
        print(f"{region} — {total}")
        for city, count in cities:
            print(f"    {city:<24}{count:>5}")
    print(f"Всего: {store.count()}")


def show(store: JobStore, limit: int, translator: Translator | None = None, *, original: bool = False,
         direction: str | None = None, places: list | None = None) -> None:
    """Напечатать последние сохранённые вакансии по-русски (без запросов к переводчику)."""
    rows = store.latest(limit, direction, places)
    if not rows:
        print("Таких вакансий в базе нет." if (direction or places is not None) else "В базе пока нет вакансий.")
        return
    translator = translator or Translator(store)
    pending = 0
    for r in rows:
        ru = translator.job_ru(r, allow_machine=False)
        pending += bool(ru["untranslated"])
        print_job(r, ru, original=original)
    print("=" * 70)
    print(f"Показано {len(rows)} из {store.count()}")
    if pending:
        print(f"Без машинного перевода: {pending}. Запустите python -m korea_jobs --translate")


def show_job(store: JobStore, translator: Translator, source_id: str, *, original: bool = False) -> int:
    """Полная карточка с описанием. Описание переводится при первом показе и кешируется."""
    row = store.get(k114114.SOURCE, source_id)
    if row is None:
        print(f"Вакансии {source_id} в базе нет.")
        return 1
    print_job(row, translator.job_ru(row, with_description=True), original=original)
    print("=" * 70)
    return 0


def translate_test(translator: Translator) -> int:
    """Проверка ключа: перевести одну фразу и показать доступные модели."""
    client = translator.client
    if client is None:
        print("Ключ не задан. Впишите gemini_api_key в settings.ini (образец: settings.example.ini).")
        return 1
    sample = "주야 2교대, 월급 300만원 이상, 기숙사 제공, F-4 가능"
    print(f"Модель: {client.model}")
    try:
        ru = translator.job_ru({
            "source": "test", "source_id": "0", "url": "", "title": sample, "category": None,
            "region": None, "pay": None, "pay_amount": None, "pay_unit": None, "work_hours": None,
            "experience": None, "gender": None, "age": None, "tags": "[]", "description": "",
        })
        if ru["error"]:
            raise TranslationError(ru["error"])
        print(f"{sample}\n→ {ru['title']}")
        print("Проверка чисел: " + ("не пройдена" if ru["unverified"] else "пройдена"))
        return 0
    except TranslationError as exc:
        print(f"Ошибка: {exc}")
        try:
            models = client.list_models()
        except TranslationError as exc2:
            print(f"Список моделей получить не удалось: {exc2}")
        else:
            print("Модели, доступные вашему ключу:\n  " + "\n  ".join(models))
        return 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="korea_jobs", description="Парсер вакансий 114114korea.com")
    p.add_argument("--db", default="jobs.sqlite3", help="файл базы SQLite")
    p.add_argument("--pages", type=int, default=1, help="сколько страниц списка обойти (на странице сотни вакансий)")
    p.add_argument("--start-page", type=int, default=1)
    p.add_argument("--city1", default="", help="регион, как на сайте: 서울, 경기, 인천 ...")
    p.add_argument("--city2", default="", help="город/район: 안산시, 구로구 ...")
    p.add_argument("--cate1", default="", help="отрасль: 생산직, 서비스직, 건설직 ...")
    p.add_argument("--cate2", default="", help="подкатегория")
    p.add_argument("--keyword", default="", help="поисковое слово")
    p.add_argument("--max-jobs", type=int, default=None, help="остановиться после N карточек")
    p.add_argument("--refresh", action="store_true", help="перекачать и уже сохранённые вакансии")
    p.add_argument("--delay", type=float, default=2.0, help="минимальная пауза между запросами, сек")
    p.add_argument("--delay-max", type=float, default=None, help="максимальная пауза (по умолчанию delay*2)")
    p.add_argument("--show", type=int, nargs="?", const=10, default=None, metavar="N",
                   help="ничего не скачивать, показать последние N вакансий из базы (по умолчанию 10)")
    p.add_argument("--job", metavar="ID", default=None,
                   help="показать одну вакансию с описанием по-русски (описание переводится при первом показе)")
    p.add_argument("--direction", metavar="РАЗДЕЛ", default=None,
                   help="вместе с --show: только одно направление, например Завод, Стройка, Корабелка")
    p.add_argument("--region", metavar="МЕСТО", default=None,
                   help="вместе с --show: только регион или город, по-русски или по-корейски (Ансан, 안산, Кёнгидо)")
    p.add_argument("--regions", action="store_true", help="сколько вакансий в каждом регионе и городе")
    p.add_argument("--directions", action="store_true", help="сколько вакансий в каждом направлении")
    p.add_argument("--classify", action="store_true",
                   help="заново определить направления всех вакансий (после изменения правил)")
    p.add_argument("--ko", action="store_true", help="в --show и --job печатать и корейский оригинал")
    p.add_argument("--config", default="settings.ini", help="файл настроек перевода")
    p.add_argument("--translate", action="store_true",
                   help="ничего не скачивать, перевести то, что ещё не переведено")
    p.add_argument("--with-descriptions", action="store_true",
                   help="вместе с --translate: перевести и описания, не дожидаясь первого показа")
    p.add_argument("--no-translate", action="store_true", help="при обходе не обращаться к переводчику")
    p.add_argument("--translate-test", action="store_true", help="проверить ключ переводчика на одной фразе")
    p.add_argument("--log", metavar="ФАЙЛ", default=None,
                   help="писать журнал в файл (для запуска по расписанию без окна)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):  # корейский и русский текст в консоли Windows
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    setup_logging(args.log, verbose=args.verbose)
    try:
        settings = load_settings(args.config)
    except ValueError as exc:
        print(exc)
        return 2

    try:
        direction = directions.parse(args.direction) if args.direction else None
    except ValueError as exc:
        print(exc)
        return 2

    if (args.show is not None or args.job or args.translate or args.translate_test
            or args.directions or args.classify or args.regions or args.region or args.direction):
        store = JobStore(args.db)
        try:
            translator = build_translator(store, settings)
            directions.classify_rules(store, all_rows=args.classify)
            if args.classify:
                try:
                    asked = directions.classify_pending(store, translator.client)
                except TranslationError as exc:
                    print(f"Gemini не ответил, спорные вакансии остались в «Прочем»: {exc}")
                else:
                    print(f"Направление уточнено через Gemini: {asked}")
            if args.directions or args.classify:
                show_directions(store)
                return 0
            if args.regions:
                show_regions(store)
                return 0
            places = None
            if args.region:
                found = regions.find_places(store, args.region)
                if not found:
                    print(f"Места «{args.region}» среди вакансий нет. Список: python -m korea_jobs --regions")
                    return 1
                print("Место: " + "; ".join(", ".join(filter(None, [pl.region, pl.city])) for pl in found))
                places = regions.find(store, args.region)
            if args.translate_test:
                return translate_test(translator)
            if args.translate:
                if translator.client is None:
                    print("Ключ не задан. Впишите gemini_api_key в settings.ini (образец: settings.example.ini).")
                    return 1
                stats = translator.publish(
                    int(float(settings["daily_jobs"])), fresh_days=int(float(settings["fresh_days"])),
                    descriptions=True if args.with_descriptions else None)
                print(f"Строк к переводу: {stats['texts']}, переведено: {stats['translated']}, "
                      f"опубликовано в боте: {stats['published']}, "
                      f"сверх дневного лимита: {stats['over_limit']}")
                return 0
            if args.job:
                return show_job(store, translator, args.job, original=args.ko)
            show(store, args.show if args.show is not None else 10, translator, original=args.ko,
                 direction=direction, places=places)
        except TranslationError as exc:
            print(f"Перевод остановлен: {exc}")
            return 1
        finally:
            store.close()
        return 0

    http = PoliteSession(min_delay=args.delay, max_delay=args.delay_max or args.delay * 2)
    store = JobStore(args.db)
    directions.classify_rules(store)  # вакансии, скачанные до появления направлений
    translator = None if args.no_translate else build_translator(store, settings)
    if translator is not None and translator.client is None:
        log.info("Ключ переводчика не задан: сохраняю без машинного перевода (см. settings.example.ini)")
    try:
        stats = crawl(store, http, pages=args.pages, start_page=args.start_page,
                      max_jobs=args.max_jobs, refresh=args.refresh, translator=translator,
                      daily_limit=int(float(settings["daily_jobs"])),
                      fresh_days=int(float(settings["fresh_days"])),
                      city1=args.city1, city2=args.city2, cate1=args.cate1,
                      cate2=args.cate2, keyword=args.keyword)
        log.info("Готово: страниц %(pages)d, в списке %(seen)d, новых %(new)d, "
                 "обновлено %(updated)d, уже были %(skipped)d, ошибок %(errors)d", stats)
        log.info("Всего в базе: %d", store.count())
    except KeyboardInterrupt:
        log.warning("Остановлено пользователем")
        return 130
    finally:
        store.close()
    return 1 if stats["errors"] and not (stats["new"] or stats["updated"] or stats["skipped"]) else 0


if __name__ == "__main__":
    sys.exit(main())
