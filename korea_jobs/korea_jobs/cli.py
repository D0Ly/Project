"""Запуск: python -m korea_jobs --pages 3 --city1 경기 --cate1 생산직"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .http import PoliteSession
from .sources import k114114
from .storage import JobStore

log = logging.getLogger("korea_jobs")


def crawl(store: JobStore, http: PoliteSession, *, pages: int, start_page: int = 1,
          max_jobs: int | None = None, refresh: bool = False, **filters: str) -> dict[str, int]:
    stats = {"pages": 0, "seen": 0, "new": 0, "updated": 0, "skipped": 0, "errors": 0}
    for page in range(start_page, start_page + pages):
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
            if store.save(job):
                stats["new"] += 1
                log.info("+ %s | %s | %s | %s", job.source_id, job.region, job.pay, job.title)
            else:
                stats["updated"] += 1
            if max_jobs and stats["new"] + stats["updated"] >= max_jobs:
                return stats
    return stats


def show(store: JobStore, limit: int) -> None:
    """Напечатать последние сохранённые вакансии."""
    rows = store.latest(limit)
    if not rows:
        print("В базе пока нет вакансий.")
        return
    for r in rows:
        print("=" * 70)
        print(f"{r['title']}")
        print(f"Регион:   {r['region'] or '-'}    Отрасль: {r['category'] or '-'}")
        print(f"Оплата:   {r['pay'] or '-'}    Часы: {r['work_hours'] or '-'}")
        print(f"Компания: {r['company'] or '-'}")
        print(f"Теги:     {', '.join(json.loads(r['tags'])) or '-'}")
        print(f"Дата:     {r['posted_at'] or '-'}")
        print(f"Ссылка:   {r['url']}")
    print("=" * 70)
    print(f"Показано {len(rows)} из {store.count()}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="korea_jobs", description="Парсер вакансий 114114korea.com")
    p.add_argument("--db", default="jobs.sqlite3", help="файл базы SQLite")
    p.add_argument("--pages", type=int, default=1, help="сколько страниц списка обойти (по 40 вакансий)")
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
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    if args.show is not None:
        for stream in (sys.stdout, sys.stderr):  # корейский текст в консоли Windows
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        store = JobStore(args.db)
        try:
            show(store, args.show)
        finally:
            store.close()
        return 0

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")

    http = PoliteSession(min_delay=args.delay, max_delay=args.delay_max or args.delay * 2)
    store = JobStore(args.db)
    try:
        stats = crawl(store, http, pages=args.pages, start_page=args.start_page,
                      max_jobs=args.max_jobs, refresh=args.refresh,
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
