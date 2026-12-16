"""Настройки из settings.ini (рядом с базой) и переменных окружения.

Пример файла — settings.example.ini. Переменные окружения GEMINI_API_KEY,
KOREA_JOBS_GEMINI_MODEL, KOREA_JOBS_DESCRIPTIONS и TELEGRAM_BOT_TOKEN важнее файла.
"""
from __future__ import annotations

import configparser
import os
from pathlib import Path

DEFAULTS = {
    "provider": "gemini",        # gemini | none
    "gemini_api_key": "",
    "gemini_model": "",          # пусто — модель по умолчанию
    "descriptions": "eager",     # eager — переводить описания сразу, пачками; lazy — при первом показе
    "min_interval": "4.5",       # пауза между запросами к переводчику, сек
    "daily_jobs": "200",         # сколько новых вакансий в день переводить и публиковать в боте; 0 — без ограничения
    # [bot]
    "bot_token": "",
    "fresh_days": "14",          # бот показывает вакансии, которые парсер видел на сайте за N дней
    "notify_minutes": "10",      # как часто бот проверяет новые вакансии для подписок
    # [schedule]
    "pages": "2",                # сколько страниц списка обходить при запуске по расписанию
    "every_hours": "2",          # как часто запускать парсер по расписанию
}
SECTIONS = {
    "translate": ("provider", "gemini_api_key", "gemini_model", "descriptions", "min_interval", "daily_jobs"),
    "bot": ("bot_token", "fresh_days", "notify_minutes"),
    "schedule": ("pages", "every_hours"),
}
ALIASES = {("bot", "token"): "bot_token"}
NUMBERS = ("min_interval", "daily_jobs", "fresh_days", "notify_minutes", "pages", "every_hours")
ENV = {
    "gemini_api_key": "GEMINI_API_KEY",
    "gemini_model": "KOREA_JOBS_GEMINI_MODEL",
    "descriptions": "KOREA_JOBS_DESCRIPTIONS",
    "bot_token": "TELEGRAM_BOT_TOKEN",
}


def load_settings(path: str | Path = "settings.ini") -> dict[str, str]:
    settings = dict(DEFAULTS)
    parser = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    if not Path(path).is_file() and Path(f"{path}.ini").is_file():
        path = f"{path}.ini"  # Проводник Windows прячет расширение: settings.ini.ini
    if Path(path).is_file():
        parser.read(path, encoding="utf-8-sig")  # Блокнот Windows добавляет BOM
        for section, keys in SECTIONS.items():
            if not parser.has_section(section):
                continue
            for key, value in parser.items(section):
                key = ALIASES.get((section, key), key)
                if key in keys:
                    settings[key] = value.strip().strip('"').strip("'")
    for key, env in ENV.items():
        if os.environ.get(env):
            settings[key] = os.environ[env].strip()
    if settings["descriptions"].lower() not in ("lazy", "eager"):
        raise ValueError("settings.ini: descriptions должно быть lazy или eager")
    for key in NUMBERS:
        if not settings[key]:
            settings[key] = DEFAULTS[key]
        try:
            float(settings[key])
        except ValueError:
            raise ValueError(f"settings.ini: {key} должно быть числом, а не «{settings[key]}»") from None
    return settings
