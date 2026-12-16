"""Защита чисел, телефонов, адресов и ссылок перед машинным переводом.

Всё, что переводчик не должен трогать, заранее приводится к готовому виду и
заключается в скобки ⟦…⟧: «300만원» → «⟦3 000 000 вон⟧», «010-1234-5678» →
«⟦010-1234-5678⟧». Модель обязана перенести такие куски без изменений, а после
перевода мы проверяем, что каждый из них на месте и что лишних цифр не появилось.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

OPEN, CLOSE = "⟦", "⟧"
_SEG_RE = re.compile(re.escape(OPEN) + r"(.*?)" + re.escape(CLOSE), re.S)

KNOWN_VISAS = {
    "C-3", "C-4", "D-2", "D-4", "D-10", "E-7", "E-8", "E-9",
    "F-1", "F-2", "F-3", "F-4", "F-5", "F-6", "G-1", "H-2",
}

_FULLWIDTH = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}
_FULLWIDTH[0x3000] = 0x20


def normalize(text: str) -> str:
    """Полноширинные цифры и латиница → обычные; убрать наши служебные скобки."""
    return text.translate(_FULLWIDTH).replace(OPEN, "[").replace(CLOSE, "]")


def fmt_int(n: int | float) -> str:
    n = int(n) if float(n).is_integer() else n
    return f"{n:,}".replace(",", " ")


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _num(s: str) -> float:
    return float(s.replace(",", ""))


_MULT = {"만": 10_000, "천": 1_000, None: 1, "": 1}
# После «만/천» без «원» деньги это или нет, решаем по следующему слову.
_AFTER_UNIT = r"(?:\s*원|(?![가-힣])|(?=\s*(?:이상|이하|부터|까지|정도|대|선|씩|으로|에서|보장|가능|지급|원)))"

_PATTERNS: list[tuple[str, str]] = [
    ("url", r"(?:https?://|www\.)[^\s<>⟦⟧]+"),
    ("email", r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    ("phone", r"(?<![\d-])(?:0\d{1,2}[-.\s]?\d{3,4}[-.\s]?\d{4}|1[5-9]\d{2}-?\d{4})(?![\d-])"),
    ("address", r"(?:[가-힣]+(?:특별시|광역시|도|시|군|구)\s+)+[가-힣0-9]+(?:로|길|동|읍|면|리|가)"
                r"\s*\d+(?:-\d+)?(?:번길\s*\d+(?:-\d+)?|번지)?"),
    ("money_range", r"(?P<r1>\d[\d,]*(?:\.\d+)?)\s*[~\-–]\s*(?P<r2>\d[\d,]*(?:\.\d+)?)\s*"
                    r"(?P<ru>만|천)" + _AFTER_UNIT),
    ("money_mc", r"(?P<c1>\d+)\s*만\s*(?P<c2>\d+)\s*천" + _AFTER_UNIT),
    ("money_unit", r"(?P<u1>\d[\d,]*(?:\.\d+)?)\s*(?P<uu>만|천)" + _AFTER_UNIT),
    ("money_won", r"(?P<w1>\d[\d,]*(?:\.\d+)?)\s*원"),
    # «급여400이상», «급여 350~400», «월 300»: сумма в 만원 без единицы.
    ("money_bare", r"(?<![\d가-힣])(?P<bp>급여|월급여|월급|월수령|실수령액?|월평균|월)\s*(?P<b1>[1-9]\d{2})"
                   r"(?:\s*[~\-–]\s*(?P<b2>[1-9]\d{2}))?"
                   r"(?![\d,.:%]|\s*(?:만|천|원|시간|명|일|세|년|개|분|회|주|교대))"),
    # «현대 1차 협력업체» — поставщик первого уровня
    ("tier", r"(?P<tn>[123])\s*차\s*(?:협력\s*(?:업체|사)|벤더|밴더)"),
    ("shift", r"(?P<sj>\d)\s*조\s*(?P<sk>\d)\s*교대"),
    ("shift2", r"(?:주야\s*간?\s*)?(?P<s2>[23])\s*교대"),
    ("insurance", r"4\s*대\s*보험"),
    ("weekdays", r"주\s*(?P<wd>[1-7])\s*일(?!\s*[이전후간])"),
    ("visa", r"(?<![A-Za-z0-9])(?P<vl>[CDEFGH])\s?-?\s?(?P<vn>\d{1,2})(?P<vs>-\d{1,2})?(?![0-9A-Za-z])"),
    ("clock", r"\d{1,2}:\d{2}"),
    ("number", r"\d+(?:[.,/:\-]\d+)*%?"),
]
_RE = re.compile("|".join(f"(?P<{n}>{p})" for n, p in _PATTERNS))


def _render(m: re.Match) -> str:
    kind = m.lastgroup
    g = m.groupdict()
    if kind == "money_range":
        k = _MULT[g["ru"]]
        return f"{fmt_int(_num(g['r1']) * k)}–{fmt_int(_num(g['r2']) * k)} вон"
    if kind == "money_mc":
        return f"{fmt_int(int(g['c1']) * 10_000 + int(g['c2']) * 1_000)} вон"
    if kind == "money_unit":
        return f"{fmt_int(_num(g['u1']) * _MULT[g['uu']])} вон"
    if kind == "money_won":
        return f"{fmt_int(_num(g['w1']))} вон"
    if kind == "money_bare":
        lo = fmt_int(int(g["b1"]) * 10_000)
        return f"{lo}–{fmt_int(int(g['b2']) * 10_000)} вон" if g["b2"] else f"{lo} вон"
    if kind == "tier":
        return f"поставщик {('первого', 'второго', 'третьего')[int(g['tn']) - 1]} уровня"
    if kind == "shift":
        j, k = int(g["sj"]), int(g["sk"])
        rest = " (день, ночь и выходной по очереди)" if (j, k) == (3, 2) else ""
        return (f"{j} {plural(j, 'бригада', 'бригады', 'бригад')} на "
                f"{k} {plural(k, 'смену', 'смены', 'смен')}{rest}")
    if kind == "shift2":
        n = int(g["s2"])
        if n == 2:
            return "посменно в 2 смены (дневная и ночная чередуются)"
        return "посменно в 3 смены (утро, вечер, ночь чередуются)"
    if kind == "insurance":
        return "4 вида обязательного страхования"
    if kind == "weekdays":
        n = int(g["wd"])
        return f"{n} {plural(n, 'день', 'дня', 'дней')} в неделю"
    if kind == "visa":
        visa = f"{g['vl']}-{g['vn']}"
        if visa not in KNOWN_VISAS:
            return ""  # не виза — разбираем как обычный текст с числом
        return visa + (g["vs"] or "")
    return m.group(0).strip()


@dataclass
class Protected:
    text: str                                   # текст со скобками ⟦…⟧
    segments: list[str] = field(default_factory=list)


def protect(text: str) -> Protected:
    text = normalize(text)
    segments: list[str] = []

    def repl(m: re.Match) -> str:
        rendered = _render(m)
        if not rendered:  # ложная «виза»: защитить только цифры внутри
            return re.sub(r"\d+", lambda d: (segments.append(d.group(0)) or OPEN + d.group(0) + CLOSE),
                          m.group(0))
        segments.append(rendered)
        prefix = (m.group("bp") + " ") if m.lastgroup == "money_bare" else ""
        return prefix + OPEN + rendered + CLOSE

    return Protected(_RE.sub(repl, text), segments)


_NUMBER_WORDS = {
    "1": "один|одн|перв", "2": "два|две|дву|двое|втор", "3": "три|трёх|трех|трое|трет",
    "4": "четыр|четвер|четвёр", "5": "пят", "6": "шест", "7": "сем|седьм", "8": "восем|восьм",
    "9": "девят", "10": "десят",
}


def _key(seg: str) -> str:
    return re.sub(r"\s+", " ", seg).strip()


def restore(translated: str, segments: list[str]) -> tuple[str, list[str]]:
    """Снять скобки и проверить перевод. Возвращает (текст, список проблем)."""
    problems: list[str] = []
    found = Counter(_key(s) for s in _SEG_RE.findall(translated))
    expected = Counter(_key(s) for s in segments)
    outside = _SEG_RE.sub(" ", translated)
    for seg, n in (expected - found).items():
        # Модель иногда снимает скобки, не меняя содержимого: это не ошибка.
        while n and seg in outside:
            outside = outside.replace(seg, " ", 1)
            n -= 1
        # «1차» → «первичный», «2명» → «двое»: число словом тоже годится.
        stems = _NUMBER_WORDS.get(seg)
        if n and stems and re.search(r"(?<![а-яё])(?:" + stems + ")", outside.lower()):
            n = 0
        if n:
            problems.append(f"потеряно: {seg}" + (f" ×{n}" if n > 1 else ""))
    for seg, n in (found - expected).items():
        problems.append(f"лишнее: {seg}" + (f" ×{n}" if n > 1 else ""))
    stray = re.findall(r"\d+", outside)
    if stray:
        problems.append("цифры вне защищённых мест: " + ", ".join(stray[:5]))
    if re.search(r"[가-힣]", outside):
        problems.append("остался корейский текст")
    clean = _SEG_RE.sub(lambda m: m.group(1), translated).replace(OPEN, "").replace(CLOSE, "")
    return clean, problems


def strip(text: str) -> str:
    """Снять скобки без проверки (для словарного перевода)."""
    return _SEG_RE.sub(lambda m: m.group(1), text)
