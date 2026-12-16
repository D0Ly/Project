"""Текст карточек вакансий для Telegram (HTML-разметка)."""
from __future__ import annotations

from html import escape
from typing import Any, Mapping

LIMIT = 4000   # Telegram принимает до 4096 знаков в сообщении


def _e(value: Any) -> str:
    return escape(str(value), quote=False)


def card(row: Mapping[str, Any], ru: Mapping[str, Any]) -> str:
    """Короткая карточка: заголовок и главное."""
    lines = [f"<b>{_e(ru['title'])}</b>", ""]
    section = " / ".join(filter(None, [ru.get("direction"), ru.get("direction2")]))
    rows = [
        ("📍", ru.get("region")),
        ("🏭", section),
        ("💰", ru.get("pay")),
        ("🕒", ru.get("work_hours")),
    ]
    reqs = "; ".join(f"{name}: {ru[key]}" for name, key in
                     (("опыт", "experience"), ("пол", "gender"), ("возраст", "age")) if ru.get(key))
    rows.append(("👤", reqs))
    rows.append(("🏷", ", ".join(ru.get("tags") or [])))
    posted = (row["posted_at"] or "")[:10]
    if posted:
        rows.append(("📅", ".".join(reversed(posted.split("-")))))
    lines += [f"{icon} {_e(text)}" for icon, text in rows if text]
    return "\n".join(lines)


def details(row: Mapping[str, Any], ru: Mapping[str, Any]) -> list[str]:
    """Полная карточка с описанием, разбитая на сообщения не длиннее LIMIT."""
    head = card(row, ru)
    if row["company"]:
        head += f"\n🏢 {_e(row['company'])}"
    desc = ru.get("description") or ""
    notes = []
    if "description" in (ru.get("untranslated") or []):
        notes.append("⚠️ Описание пока не переведено, ниже оригинал.")
    if ru.get("unverified"):
        notes.append("⚠️ Перевод не прошёл проверку чисел: суммы и часы сверьте с оригиналом.")
    body = "\n".join(notes + ([_e(desc.strip())] if desc.strip() else ["Описания нет."]))
    return split(head + "\n\n" + body)


def split(text: str, limit: int = LIMIT) -> list[str]:
    """Разбить по строкам; слишком длинную строку режем по пробелу."""
    parts: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            cut = line.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            pieces, line = line[:cut], line[cut:].lstrip()
            if current:
                parts.append(current)
                current = ""
            parts.append(pieces)
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current.strip():
        parts.append(current)
    return parts or [""]
