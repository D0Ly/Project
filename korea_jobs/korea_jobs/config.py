"""Настройки из settings.ini (рядом с базой) и переменных окружения.

Пример файла — settings.example.ini. Переменные окружения GEMINI_API_KEY,
KOREA_JOBS_GEMINI_MODEL и KOREA_JOBS_DESCRIPTIONS важнее файла.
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
}
ENV = {
    "gemini_api_key": "GEMINI_API_KEY",
    "gemini_model": "KOREA_JOBS_GEMINI_MODEL",
    "descriptions": "KOREA_JOBS_DESCRIPTIONS",
}


def load_settings(path: str | Path = "settings.ini") -> dict[str, str]:
    settings = dict(DEFAULTS)
    parser = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    if not Path(path).is_file() and Path(f"{path}.ini").is_file():
        path = f"{path}.ini"  # Проводник Windows прячет расширение: settings.ini.ini
    if Path(path).is_file():
        parser.read(path, encoding="utf-8-sig")  # Блокнот Windows добавляет BOM
        if parser.has_section("translate"):
            for key, value in parser.items("translate"):
                if key in settings:
                    settings[key] = value.strip().strip('"').strip("'")
    for key, env in ENV.items():
        if os.environ.get(env):
            settings[key] = os.environ[env].strip()
    if settings["descriptions"].lower() not in ("lazy", "eager"):
        raise ValueError("settings.ini: descriptions должно быть lazy или eager")
    return settings
