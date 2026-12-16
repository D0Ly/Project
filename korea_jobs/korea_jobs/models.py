"""Общая модель вакансии, независимая от сайта-источника."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ListItem:
    """Строка из списка вакансий (до захода в карточку)."""

    source_id: str
    title: str
    url: str
    region: str | None = None      # «경기 안산시»
    category: str | None = None    # «생산직»
    list_date: str | None = None   # «12-16» как на сайте


@dataclass
class Job:
    source: str
    source_id: str
    url: str
    title: str
    region: str | None = None          # «경기 안산시»
    region1: str | None = None         # «경기»
    region2: str | None = None         # «안산시»
    category: str | None = None        # отрасль / 모집업종
    pay: str | None = None             # «시급 10,320원» как на сайте
    pay_amount: int | None = None      # 10320
    pay_unit: str | None = None        # HOUR / DAY / WEEK / MONTH / YEAR
    company: str | None = None
    work_hours: str | None = None
    pay_day: str | None = None
    location: str | None = None        # «경기 안산시 반월공단 내»
    experience: str | None = None
    gender: str | None = None
    age: str | None = None
    tags: list[str] = field(default_factory=list)
    description: str = ""
    posted_at: str | None = None       # ISO, «2026-12-16T18:30»
    valid_through: str | None = None   # «2027-01-15»
    extra: dict[str, str] = field(default_factory=dict)  # прочие поля карточки
