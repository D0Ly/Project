"""Словарный перевод структурных полей: регион, отрасль, оплата, часы, требования, теги.

Каждая функция возвращает (перевод, complete). complete=False значит, что в
строке остались корейские слова, которых нет в словаре: такую строку стоит
отдать машинному переводчику, а если его нет, показать как есть.
"""
from __future__ import annotations

import re

from . import protect
from .hangul import has_hangul, transliterate
from .protect import fmt_int, plural

REGION1 = {
    "서울": "Сеул", "부산": "Пусан", "대구": "Тэгу", "인천": "Инчхон", "광주": "Кванджу",
    "대전": "Тэджон", "울산": "Ульсан", "세종": "Седжон", "경기": "Кёнгидо",
    "강원": "Канвондо", "충북": "Чхунчхон-Пукто", "충남": "Чхунчхон-Намдо",
    "전북": "Чолла-Пукто", "전남": "Чолла-Намдо", "경북": "Кёнсан-Пукто",
    "경남": "Кёнсан-Намдо", "제주": "Чеджудо", "전국": "вся Корея",
    "충청북도": "Чхунчхон-Пукто", "충청남도": "Чхунчхон-Намдо", "전라북도": "Чолла-Пукто",
    "전라남도": "Чолла-Намдо", "경상북도": "Кёнсан-Пукто", "경상남도": "Кёнсан-Намдо",
}
_REGION1_SUFFIX = re.compile(r"(특별자치시|특별자치도|특별시|광역시|도)$")
# Окончания административных единиц: город без пометки, остальные через дефис.
_UNIT_SUFFIX = {"시": "", "군": "-гун", "구": "-гу", "읍": "-ып", "면": "-мён", "동": "-дон", "리": "-ри"}

CATEGORY = {
    "생산직": "производство", "생산": "производство", "제조": "производство",
    "서비스직": "сфера услуг", "서비스": "сфера услуг",
    "건설직": "стройка", "건설": "стройка", "건설현장": "стройка",
    "사무직": "офисная работа", "사무": "офисная работа",
    "운전직": "водители", "운전": "водители", "배달": "доставка",
    "판매직": "продажи", "판매": "продажи", "영업": "продажи",
    "농업": "сельское хозяйство", "어업": "рыболовство", "농어업": "сельское хозяйство и рыболовство",
    "농축산": "сельское хозяйство", "축산": "животноводство",
    "식당": "рестораны и кафе", "요식업": "рестораны и кафе", "주방": "кухня",
    "물류": "склады и логистика", "택배": "сортировка посылок",
    "청소": "уборка", "가사": "помощь по дому", "간병": "уход за больными",
    "숙박": "гостиницы", "모텔": "мотели", "미용": "салоны красоты",
    "일용직": "подённая работа", "단순노무": "неквалифицированный труд",
    "기술직": "технические специальности", "전문직": "специалисты",
    "통역": "устный перевод", "번역": "письменный перевод", "통번역": "перевод",
    "교육": "образование", "무역": "торговля", "IT": "IT", "기타": "прочее",
}

PAY_UNIT = {
    "시급": "в час", "일급": "в день", "일당": "в день", "주급": "в неделю",
    "월급": "в месяц", "연봉": "в год",
}
PAY_UNIT_CODE = {"HOUR": "в час", "DAY": "в день", "WEEK": "в неделю", "MONTH": "в месяц", "YEAR": "в год"}

TAGS = {
    "숙소제공": "общежитие", "통근버스": "служебный автобус", "식사제공": "питание",
    "주급": "оплата раз в неделю", "일당": "оплата за день", "가불가능": "можно аванс",
    "초보가능": "можно без опыта", "4대보험": "4 вида страхования", "정규직": "в штат",
    "장기": "надолго", "단기": "временная", "야간": "ночная смена", "주간": "дневная смена",
    "교대근무": "посменно", "주5일": "5 дней в неделю", "부부가능": "можно парам",
    "남": "мужчины", "남자": "мужчины", "남성": "мужчины",
    "여": "женщины", "여자": "женщины", "여성": "женщины",
}

GENDER = {
    "무관": "любой", "남녀": "любой", "남녀무관": "любой", "성별무관": "любой",
    "남": "мужчины", "남자": "мужчины", "남성": "мужчины",
    "여": "женщины", "여자": "женщины", "여성": "женщины",
}

_ANY = {"무관", "제한없음", "제한 없음", "연령무관", "경력무관"}

# Короткие фразы из полей «часы» и «оплата». Длинные идут раньше коротких.
PHRASES = [
    ("면접 후 결정", "после собеседования"), ("면접후 결정", "после собеседования"),
    ("면접 후 협의", "после собеседования"), ("면접후 협의", "после собеседования"),
    ("회사내규에 따름", "по правилам компании"), ("회사 내규에 따름", "по правилам компании"),
    ("회사내규", "по правилам компании"),
    ("시간협의", "часы по договорённости"), ("시간 협의", "часы по договорённости"),
    ("협의가능", "можно договориться"), ("협의 가능", "можно договориться"),
    ("협의", "по договорённости"),
    ("주야간", "день/ночь"), ("주야", "день/ночь"), ("교대근무", "сменная работа"),
    ("교대", "посменно"), ("주간", "дневная смена"), ("야간", "ночная смена"),
    ("심야", "поздняя ночь"), ("풀타임", "полный день"), ("파트타임", "неполный день"),
    ("잔업", "сверхурочные"), ("특근", "работа в выходные"),
    ("휴게시간", "перерыв"), ("휴게", "перерыв"), ("점심시간", "обед"),
    ("평일", "будни"), ("주말", "выходные"), ("공휴일", "праздники"), ("격주", "через неделю"),
    ("월~금", "пн–пт"), ("월~토", "пн–сб"), ("월~일", "пн–вс"),
    ("월요일", "понедельник"), ("화요일", "вторник"), ("수요일", "среда"),
    ("목요일", "четверг"), ("금요일", "пятница"), ("토요일", "суббота"), ("일요일", "воскресенье"),
    ("세전", "до вычета налогов"), ("세후", "на руки"), ("별도", "отдельно"),
    ("있음", "есть"), ("없음", "нет"), ("가능", "возможно"), ("포함", "включая"),
    ("당일지급", "выплата в день работы"), ("당일 지급", "выплата в день работы"),
    ("지급", "выплата"), ("매월", "каждый месяц"), ("매주", "каждую неделю"), ("당일", "в тот же день"),
    ("말일", "последний день месяца"), ("익월", "следующего месяца"),
    ("및", "и"), ("또는", "или"),
]


def _years(n: int) -> str:
    return f"{n} {plural(n, 'года', 'лет', 'лет')}"


def _finish(text: str) -> tuple[str, bool]:
    text = re.sub(r"\s+", " ", protect.strip(text))
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+([),])", r"\1", text).strip(" ,/")
    return text, not has_hangul(text)


def _phrases(text: str) -> str:
    for ko, ru in PHRASES:
        text = text.replace(ko, f" {ru} ")
    return text


def _hours(text: str) -> str:
    """«오전 9시 30분», «오후 6시», «8시간» → «9:30», «18:00», «8 ч»."""
    def clock(m: re.Match) -> str:
        h, mm = int(m.group("h")), int(m.group("m") or 0)
        if m.group("half"):
            mm = 30
        ap = m.group("ap")
        if ap in ("오후", "저녁", "밤") and h < 12:
            h += 12
        if ap in ("오전", "아침", "새벽") and h == 12:
            h = 0
        return f" {h}:{mm:02d} "
    text = re.sub(r"(?P<n>\d+)\s*시간\s*(?:(?P<m>\d+)\s*분)?",
                  lambda m: f" {m.group('n')} ч" + (f" {m.group('m')} мин " if m.group("m") else " "), text)
    text = re.sub(r"(?P<ap>오전|오후|아침|저녁|새벽|밤)?\s*(?P<h>\d{1,2})\s*시\s*(?:(?P<m>\d{1,2})\s*분|(?P<half>반))?",
                  clock, text)
    return re.sub(r"(\d+)\s*분", r"\1 мин", text)


def region(value: str | None) -> tuple[str, bool]:
    if not value:
        return "", True
    parts = value.split()
    first = parts[0]
    head = REGION1.get(first) or REGION1.get(_REGION1_SUFFIX.sub("", first))
    out: list[str] = []
    if head:
        out.append(head)
        parts = parts[1:]
    for p in parts:
        if not has_hangul(p):
            out.append(p)
            continue
        suffix = ""
        if (len(p) > 2 or p.endswith("구")) and p[-1] in _UNIT_SUFFIX:  # «북구» → «Пук-гу»
            suffix, p = _UNIT_SUFFIX[p[-1]], p[:-1]
        out.append(transliterate(p) + suffix)
    return ", ".join(out), True


def category(value: str | None) -> tuple[str, bool]:
    if not value:
        return "", True
    parts = [p.strip() for p in re.split(r"[/,·>]", value) if p.strip()]
    done = [CATEGORY.get(p) for p in parts]
    if all(done):
        return ", ".join(dict.fromkeys(done)), True
    return value, False


def pay(value: str | None, amount: int | None = None, unit: str | None = None) -> tuple[str, bool]:
    if not value:
        if amount:
            return f"{fmt_int(amount)} вон {PAY_UNIT_CODE.get(unit or '', '')}".strip(), True
        return "", True
    text = protect.normalize(value)
    unit_ru = ""
    for ko, ru in PAY_UNIT.items():
        if ko in text:
            unit_ru = ru
            text = text.replace(ko, " ", 1)
            break
    text = protect.protect(text).text
    seg = r"(⟦[^⟧]*⟧)"
    text = re.sub(seg + r"\s*이상", r"от \1", text)
    text = re.sub(seg + r"\s*이하", r"до \1", text)
    text = re.sub(seg + r"\s*~\s*" + seg, r"\1 – \2", text)
    text = _phrases(text)
    text, ok = _finish(text)
    if unit_ru:
        # «3 000 000 вон в месяц (до вычета налогов)»
        m = re.match(r"((?:от |до )?[\d ]+(?:–[\d ]+)?вон(?: – [\d ]+ вон)?)\s*(.*)", text)
        if m:
            rest = m.group(2).strip()
            if rest and not rest.startswith("("):
                rest = f"({rest})"
            text = f"{m.group(1).strip()} {unit_ru} {rest}".strip()
        else:
            text = f"{text} (оплата {unit_ru})" if text else f"оплата {unit_ru}"
    return text, ok


def work_hours(value: str | None) -> tuple[str, bool]:
    if not value:
        return "", True
    text = protect.normalize(value)
    text = _hours(text)
    text = protect.protect(text).text
    text = _phrases(text)
    text = re.sub(r"\s*~\s*", " – ", text)
    return _finish(text)


def age(value: str | None) -> tuple[str, bool]:
    if not value:
        return "", True
    text = protect.normalize(value).strip()
    if text in _ANY:
        return "любой", True
    text = re.sub(r"만\s*(?=\d)", "", text)  # «만 40세» — полных лет
    rules = [
        (r"(\d+)\s*세?\s*[~\-–]\s*(\d+)\s*세", lambda m: f"{m.group(1)}–{m.group(2)} лет"),
        (r"(\d+)\s*대\s*[~\-–]\s*(\d+)\s*대", lambda m: f"{m.group(1)}–{int(m.group(2)) + 9} лет"),
        (r"(\d+)\s*세\s*(?:이하|까지|미만)", lambda m: f"до {_years(int(m.group(1)))}"),
        (r"[~\-–]\s*(\d+)\s*세", lambda m: f"до {_years(int(m.group(1)))}"),
        (r"(\d+)\s*세\s*(?:이상|부터|~)", lambda m: f"от {_years(int(m.group(1)))}"),
        (r"(\d+)\s*대", lambda m: f"{m.group(1)}–{int(m.group(1)) + 9} лет"),
        (r"(\d+)\s*세", lambda m: _years(int(m.group(1))).replace("года", "год")),
    ]
    for pattern, fn in rules:
        text = re.sub(pattern, fn, text)
    return _finish(_phrases(text))


def experience(value: str | None) -> tuple[str, bool]:
    if not value:
        return "", True
    text = protect.normalize(value).strip()
    if text in _ANY:
        return "не требуется", True
    rules = [
        (r"경력\s*(\d+)\s*년\s*(?:이상|↑)", lambda m: f"опыт от {_years(int(m.group(1)))}"),
        (r"(\d+)\s*년\s*(?:이상|↑)", lambda m: f"от {_years(int(m.group(1)))}"),
        (r"(\d+)\s*개월\s*(?:이상|↑)", lambda m: f"от {m.group(1)} мес."),
        (r"(\d+)\s*년", lambda m: f"{m.group(1)} {plural(int(m.group(1)), 'год', 'года', 'лет')}"),
        (r"(\d+)\s*개월", lambda m: f"{m.group(1)} мес."),
        (r"신입\s*[/·,]\s*경력", lambda m: "с опытом и без"),
        (r"경력자?\s*우대", lambda m: "опыт будет преимуществом"),
        (r"신입", lambda m: "без опыта"),
        (r"경력자?", lambda m: "с опытом"),
    ]
    for pattern, fn in rules:
        text = re.sub(pattern, fn, text)
    return _finish(_phrases(text))


def gender(value: str | None) -> tuple[str, bool]:
    if not value:
        return "", True
    text = value.strip()
    if text in GENDER:
        return GENDER[text], True
    return value, False


def tag(value: str) -> tuple[str, bool]:
    if value in TAGS:
        return TAGS[value], True
    if not has_hangul(value):
        return value, True  # визы: F-4, H-2, E-9
    if value.startswith("경력 "):
        ru, ok = experience(value[3:])
        return f"опыт: {ru}", ok
    return value, False


def tags(values: list[str]) -> tuple[list[str], bool]:
    out, complete = [], True
    for v in values:
        ru, ok = tag(v)
        complete = complete and ok
        if ru not in out:
            out.append(ru)
    return out, complete


FIELDS = {
    "category": category, "region": region, "pay": pay, "work_hours": work_hours,
    "experience": experience, "gender": gender, "age": age,
}
