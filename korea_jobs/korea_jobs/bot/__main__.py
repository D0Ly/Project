"""Запуск бота: .venv\\Scripts\\python -m korea_jobs.bot (из папки korea_jobs)."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from ..cli import setup_logging
from ..config import load_settings

log = logging.getLogger("korea_jobs.bot")


def _single_instance(path: Path):
    """Второй экземпляр бота сразу выходит: Telegram не даёт двум ботам с одним токеном читать сообщения."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle   # держим открытым, пока бот работает


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="korea_jobs.bot", description="Telegram-бот с вакансиями")
    p.add_argument("--db", default="jobs.sqlite3", help="файл базы SQLite (тот же, что у парсера)")
    p.add_argument("--config", default="settings.ini", help="файл настроек")
    p.add_argument("--log", metavar="ФАЙЛ", default=None, help="писать журнал в файл")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    setup_logging(args.log, verbose=args.verbose)
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    try:
        settings = load_settings(args.config)
    except ValueError as exc:
        log.error("%s", exc)
        return 2
    if not settings["bot_token"]:
        log.error("Токен бота не задан. Впишите его в settings.ini, раздел [bot], строка token = "
                  "(как получить токен, см. README, раздел «Telegram-бот»).")
        return 2
    if not Path(args.db).is_file():
        log.error("Базы %s нет. Сначала запустите парсер: .venv\\Scripts\\python -m korea_jobs --pages 1",
                  args.db)
        return 2
    lock = _single_instance(Path(args.db).resolve().parent / "logs" / "bot.lock")
    if lock is None:
        log.info("Бот уже запущен, второй экземпляр не нужен.")
        return 0

    from .app import run   # aiogram импортируем, только когда он точно нужен

    try:
        asyncio.run(run(settings, args.db))
    except KeyboardInterrupt:
        log.info("Бот остановлен")
    except Exception as exc:
        from aiogram.exceptions import TelegramUnauthorizedError
        from aiogram.utils.token import TokenValidationError
        if isinstance(exc, (TelegramUnauthorizedError, TokenValidationError)):
            log.error("Telegram не принял токен. Проверьте строку token в settings.ini: "
                      "её надо скопировать из сообщения @BotFather целиком.")
            return 2
        log.exception("Бот остановился из-за ошибки")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
