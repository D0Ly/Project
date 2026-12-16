"""Регионы и города: сводка и поиск по названию (по-русски или по-корейски).

В базе регион хранится как на сайте: region1 — провинция или город-метрополия
(«경기», «서울»), region2 — город или район («안산시», «구로구»).
"""
from __future__ import annotations

from .translate import dictionary


def names(region1: str | None, region2: str | None = None) -> tuple[str, str]:
    """Русские названия: («Кёнгидо», «Ансан»)."""
    ru1 = dictionary.region(region1)[0] if region1 else ""
    if not region2:
        return ru1, ""
    full = dictionary.region(f"{region1 or ''} {region2}".strip())[0]
    ru2 = full[len(ru1):].lstrip(", ") if ru1 and full.startswith(ru1) else full
    return ru1, ru2


def _forms(ko: str, ru: str) -> set[str]:
    """Варианты написания: «안산시», «안산», «ансан», «куро-гу», «куро»."""
    forms = {ko.lower(), ru.lower()}
    if len(ko) > 2 and ko[-1] in "시군구":
        forms.add(ko[:-1])
    forms.add(ru.lower().split("-")[0])
    forms.add(ru.lower().replace("ё", "е"))
    return {f for f in forms if f}


def find(store, query: str) -> list[tuple[str, str | None]]:
    """Найти регион или город по названию. Может вернуть несколько мест с одним именем."""
    q = query.strip().lower()
    q_plain = q.replace("ё", "е")
    exact: list[tuple[str, str | None]] = []
    prefix: list[tuple[str, str | None]] = []
    seen1: set[str] = set()
    for region1, region2, _ in store.region_counts():
        if not region1:
            continue
        ru1, ru2 = names(region1, region2)
        if region1 not in seen1:
            seen1.add(region1)
            forms = _forms(region1, ru1)
            if q in forms or q_plain in forms:
                exact.append((region1, None))
            elif any(f.startswith(q) or f.startswith(q_plain) for f in forms):
                prefix.append((region1, None))
        if region2:
            forms = _forms(region2, ru2)
            if q in forms or q_plain in forms:
                exact.append((region1, region2))
            elif any(f.startswith(q) or f.startswith(q_plain) for f in forms):
                prefix.append((region1, region2))
    return exact or prefix


def summary(store) -> list[tuple[str, int, list[tuple[str, int]]]]:
    """[(регион, всего, [(город, число), ...]), ...] по убыванию числа вакансий."""
    groups: dict[str, dict[str, int]] = {}
    for region1, region2, count in store.region_counts():
        ru1, ru2 = names(region1, region2)
        cities = groups.setdefault(ru1 or "не указан", {})
        key = ru2 or "без города"
        cities[key] = cities.get(key, 0) + count
    out = [(r, sum(c.values()), sorted(c.items(), key=lambda kv: -kv[1])) for r, c in groups.items()]
    return sorted(out, key=lambda item: -item[1])
