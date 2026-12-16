"""Регионы и города: сводка и поиск по названию (по-русски или по-корейски).

В базе регион хранится как на сайте: region1 — провинция или город-метрополия
(«경기», «서울»), region2 — город или район («안산시», «구로구»).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .translate import dictionary

# Полные официальные названия → краткие, как на сайте.
_REGION1_SHORT = {
    "충청북": "충북", "충청남": "충남", "전라북": "전북", "전라남": "전남",
    "경상북": "경북", "경상남": "경남",
}
_REGION1_SUFFIX = re.compile(r"(특별자치시|특별자치도|특별시|광역시|도)$")


def canonical(region1: str | None, region2: str | None = None) -> tuple[str, str]:
    """Единый ключ места, чтобы разные написания не давали дублей.

    «경기도 안산», «경기  안산시», «경기 안산시» → («경기», «안산»);
    «서울특별시», «서울» → «서울»; «충청남도», «충남» → «충남».
    """
    r1 = re.sub(r"\s+", "", region1 or "")
    if len(r1) > 2:
        r1 = _REGION1_SUFFIX.sub("", r1)
    r1 = _REGION1_SHORT.get(r1, r1)
    r2 = re.sub(r"\s+", " ", region2 or "").strip().lower()
    parts = [p[:-1] if len(p) > 2 and p[-1] in "시군구" else p for p in r2.split()]
    return r1, " ".join(parts)


@dataclass
class Place:
    """Одно место в списке: регион или город со всеми написаниями, встретившимися в базе."""
    region: str                     # «Кёнгидо»
    city: str                       # «Ансан» или "" для региона целиком
    count: int = 0
    variants: list[tuple[str, str | None]] = field(default_factory=list)  # как записано в базе
    korean: set[str] = field(default_factory=set)


def places(store, **filters) -> tuple[dict[str, Place], dict[tuple[str, str], Place]]:
    """Все места из базы: (регионы по ключу, города по ключу). Строится из самих вакансий.

    filters передаются в store.region_counts (например ready=True для бота).
    """
    region_places: dict[str, Place] = {}
    city_places: dict[tuple[str, str], Place] = {}
    for region1, region2, count in store.region_counts(**filters):
        if not region1:
            continue
        k1, k2 = canonical(region1, region2)
        ru1, ru2 = names(k1, region2)
        rp = region_places.setdefault(k1, Place(ru1, ""))
        rp.count += count
        rp.korean.add(k1)
        rp.variants.append((region1, region2))
        if k2:
            cp = city_places.setdefault((k1, k2), Place(ru1, ru2))
            cp.count += count
            cp.korean.update({region2.strip(), k2})
            cp.variants.append((region1, region2))
    return region_places, city_places




def names(region1: str | None, region2: str | None = None) -> tuple[str, str]:
    """Русские названия: («Кёнгидо», «Ансан»)."""
    ru1 = dictionary.region(region1)[0] if region1 else ""
    if not region2:
        return ru1, ""
    full = dictionary.region(f"{region1 or ''} {region2}".strip())[0]
    ru2 = full[len(ru1):].lstrip(", ") if ru1 and full.startswith(ru1) else full
    return ru1, ru2


def _matches(place: Place, q: str) -> int:
    """2 — точное совпадение, 1 — совпадает начало, 0 — нет."""
    ru = place.city or place.region
    forms = {k.lower() for k in place.korean} | {ru.lower(), ru.lower().split("-")[0]}
    forms |= {f.replace("ё", "е") for f in forms}
    q_plain = q.replace("ё", "е")
    if q in forms or q_plain in forms:
        return 2
    return 1 if any(f.startswith(q) or f.startswith(q_plain) for f in forms) else 0


def find_places(store, query: str) -> list[Place]:
    """Места, подходящие под название (по-русски или по-корейски, можно не целиком)."""
    q = re.sub(r"\s+", " ", query).strip().lower()
    if not q:
        return []
    region_places, city_places = places(store)
    scored = [(p, _matches(p, q)) for p in [*region_places.values(), *city_places.values()]]
    best = max((score for _, score in scored), default=0)
    return [p for p, score in scored if score == best and score > 0]


def find(store, query: str) -> list[tuple[str, str | None]]:
    """То же, но в виде списка (region1, region2) для JobStore.latest(places=...)."""
    out: list[tuple[str, str | None]] = []
    for place in find_places(store, query):
        for variant in place.variants:
            if variant not in out:
                out.append(variant)
    return out


def summary(store) -> list[tuple[str, int, list[tuple[str, int]]]]:
    """[(регион, всего, [(город, число), ...]), ...] по убыванию числа вакансий."""
    region_places, city_places = places(store)
    out = []
    for key, rp in region_places.items():
        cities = sorted(((cp.city, cp.count) for (k1, _), cp in city_places.items() if k1 == key),
                        key=lambda kv: -kv[1])
        rest = rp.count - sum(c for _, c in cities)
        if rest:
            cities.append(("без города", rest))
        out.append((rp.region, rp.count, cities))
    return sorted(out, key=lambda item: -item[1])
