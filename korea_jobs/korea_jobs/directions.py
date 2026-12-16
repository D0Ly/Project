"""Направления работ: Завод, Стройка, Корабелка, Море, Поля ...

Направление определяется в три шага:
1. по ключевым словам в заголовке и по отрасли, которую указал работодатель;
2. если заголовок ничего не дал — по ключевым словам в описании;
3. если и так неясно — спрашиваем Gemini (classify_pending), иначе «Прочее».
"""
from __future__ import annotations

import logging
import re
from typing import Any, Mapping

log = logging.getLogger(__name__)

# код → название в боте (порядок = порядок показа)
DIRECTIONS: dict[str, str] = {
    "factory": "Завод",
    "construction": "Стройка",
    "shipyard": "Корабелка",
    "sea": "Море",
    "fields": "Поля",
    "livestock": "Фермы",
    "warehouse": "Склад",
    "food": "Общепит",
    "lodging": "Мотели и гостиницы",
    "cleaning": "Уборка и быт",
    "driving": "Водители и доставка",
    "other": "Прочее",
}

DESCRIPTIONS: dict[str, str] = {
    "factory": "сборка, упаковка, проверка, литьё, пресс, станки, пищевое производство",
    "construction": "разнорабочие на стройке, арматура, опалубка, отделка, демонтаж, строительная техника",
    "shipyard": "верфи, сварка и покраска на судах, строительные леса на кораблях, порт",
    "sea": "рыболовные суда, морские фермы, переработка рыбы и водорослей",
    "fields": "посадка, сбор урожая, теплицы, сады",
    "livestock": "животноводство: свинарники, коровники, птицефабрики",
    "warehouse": "погрузка и разгрузка, сортировка посылок, логистические центры",
    "food": "рестораны и кафе: кухня, зал, посуда",
    "lodging": "мотели, гостиницы, пансионы: уборка номеров, приём гостей",
    "cleaning": "уборка, прачечные, помощь по дому, уход за больными и пожилыми",
    "driving": "водители, курьеры, доставка, вилочный погрузчик",
    "other": "офис, переводчики, продажи, салоны и всё остальное",
}

# Ключевые слова. Завод — самое общее направление, поэтому его слова весят меньше:
# «조선소 용접» должно попасть в Корабелку, а не в Завод.
_KEYWORDS: dict[str, tuple[float, str]] = {
    "shipyard": (3, r"조선소|조선업|조선(?![족인동])|선박|중공업|족장|취부|탑재|선체|도크|한화오션|삼성중공업|"
                    r"현대미포|삼호중공업|HD현대|항만|부두|하역"),
    "sea": (3, r"양식장|어선|선원|수산|어업|어장|통발|김\s?공장|김\s?양식|김\s?가공|조미김|마른김|"
               r"굴\s?양식|굴\s?공장|굴\s?까기|박신|(?<!제)전복|멸치|꽃게|미역|다시마|활어|건어물"),
    "livestock": (3, r"축산|축사|양돈|돈사|돼지\s?농장|양계|계사|닭\s?농장|목장|우사|젖소|한우|오리\s?농장|"
                     r"농장\s?관리|부화장|사료\s?급여"),
    "fields": (2, r"(?<![돈계지닭리])(?<![돈계지닭리]\s)농장|농사|농업|농촌|밭일|밭\s?작업|[가-힣]밭|수확|비닐하우스|(?<!모델)하우스(?!키핑)|"
                  r"과수원|딸기|고추|배추|양파|마늘|깻잎|상추|토마토|사과\s?(?:따기|농장|선별)|모종|인삼|버섯|"
                  r"화훼|묘목|농산물\s?선별"),
    "construction": (2, r"건설|공사|노가다|철근|형틀|목수|거푸집|타설|콘크리트|레미콘|미장(?!원)|(?<!스)타일|방수|철거|해체|"
                        r"인테리어|조공|잡부|토목|알폼|갱폼|비계|샤시|샷시|판넬|도배|장판(?!매)|석공|조적|견출|"
                        r"굴삭기|포크레인|굴착기|인력\s?사무소|인테리어|전기\s?공사|설비\s?공사|덕트|배관공"),
    "warehouse": (2, r"물류|상하차|택배|분류\s?작업|피킹|창고|쿠팡|까대기|입출고|소분|집품|허브"),
    "food": (2, r"식당|주방|홀\s?서빙|서빙|설거지|찬모|조리|고깃집|음식점|카페|뷔페|요리사|반찬|"
                r"구이|국밥|횟집|중식당|일식집|한식당|한식\s?뷔페|분식|치킨|주방\s?보조|홀\s?(?:직원|담당|매니저|알바)"),
    "lodging": (2, r"모텔|호텔|펜션|리조트|객실|룸\s?메이드|베딩|숙박|게스트\s?하우스|하우스키핑|캐셔|당번"),
    "cleaning": (2, r"청소|미화|세탁|가사|간병|요양|베이비\s?시터|입주\s?도우미|가사\s?도우미|세차|"
                    r"산후|육아|돌봄|크리닝|클리닝"),
    "driving": (2, r"운전|배달|지게차|화물|택시|덤프|탁송|배송|퀵|라이더|트럭|기사님|기사\s?(?:모집|구)|버스\s?기사|납품\s?기사"),
    "factory": (1, r"공장|생산|제조|조립|포장|검사|사출|프레스|용접|CNC|MCT|가공|도금|주조|단조|식품|"
                   r"반도체|자동차\s?부품|전자|공단|라인|오퍼레이터|교대|도계|육가공|김치|PCB|SMT|"
                   r"도장|성형|금형|자재|압출|절단|연마|세척|선별|기계|제품|부품|품질"),
    "other": (1.5, r"사무|통역|번역|영업|판매|마트|편의점|미용|마사지|네일|상담|강사|경리|무역|디자인|"
                   r"경비|주유"),
}
_COMPILED = {code: (weight, re.compile(pattern)) for code, (weight, pattern) in _KEYWORDS.items()}

# Отрасль с сайта (поле category) → направление. Весит как одно слово в заголовке.
_CATEGORY = [
    (r"생산|제조", "factory"), (r"건설", "construction"), (r"농업|농축", "fields"), (r"축산", "livestock"),
    (r"어업|수산", "sea"), (r"물류|택배", "warehouse"), (r"식당|요식|외식|식음료|주방|음식", "food"),
    (r"숙박|모텔|호텔", "lodging"), (r"청소|가사|간병", "cleaning"), (r"운전|배달|운송", "driving"),
    (r"사무|판매|매장|영업|상담|통역|번역|교육|미용|IT", "other"),
]


def _score(text: str) -> dict[str, float]:
    scores: dict[str, float] = {}
    for code, (weight, regex) in _COMPILED.items():
        hits = {m.group(0) for m in regex.finditer(text)}
        if hits:
            scores[code] = weight * min(len(hits), 3)
    return scores


def classify(title: str | None, category: str | None = None,
             description: str | None = None) -> tuple[str | None, str | None]:
    """Определить направление по правилам. Возвращает (основное, второе) или (None, None)."""
    scores = _score(title or "")
    for pattern, code in _CATEGORY:
        if category and re.search(pattern, category):
            scores[code] = scores.get(code, 0) + 1
            break
    if not scores or set(scores) == {"other"}:
        # Заголовок ничего не сказал: смотрим начало описания (дальше идут условия и шум).
        for code, value in _score((description or "")[:400]).items():
            scores[code] = scores.get(code, 0) + value * 0.5
    if not scores:
        return None, None
    order = list(DIRECTIONS)
    # При равном счёте побеждает более узкое направление (у него вес слов выше).
    ranked = sorted(scores, key=lambda c: (-scores[c], -_KEYWORDS[c][0], order.index(c)))
    main = ranked[0]
    second = ranked[1] if len(ranked) > 1 and scores[ranked[1]] >= 2 and ranked[1] != "other" else None
    return main, second


def classify_row(row: Mapping[str, Any]) -> tuple[str | None, str | None]:
    return classify(row["title"], row["category"], row["description"])


RULES_VERSION = 2   # поднять при изменении правил: база переразметится при следующем запуске


def classify_rules(store, *, all_rows: bool = False) -> int:
    """Проставить направление по правилам: новым вакансиям, а после смены правил — всем."""
    if store.conn.execute("PRAGMA user_version").fetchone()[0] != RULES_VERSION:
        all_rows = True
        store.conn.execute(f"PRAGMA user_version = {RULES_VERSION}")
        store.conn.commit()
    done = 0
    for row in store.jobs_for_direction(all_rows):
        main, second = classify_row(row)
        if main:
            store.set_direction(row["id"], main, second, "rules")
        elif row["direction_source"] != "gemini":
            store.set_direction(row["id"], "other", None, "default")
        done += 1
    return done


def classify_pending(store, client, batch: int = 40) -> int:
    """Спросить Gemini про вакансии, которые правила не определили. Возвращает число определённых."""
    if client is None:
        return 0
    rows = store.jobs_by_direction_source("default")
    done = 0
    for i in range(0, len(rows), batch):
        chunk = rows[i:i + batch]
        texts = [" | ".join(filter(None, [r["title"], r["category"], (r["description"] or "")[:300]]))
                 for r in chunk]
        answers = client.classify(texts, {c: f"{DIRECTIONS[c]}: {DESCRIPTIONS[c]}" for c in DIRECTIONS})
        for row, code in zip(chunk, answers):
            if code in DIRECTIONS:
                store.set_direction(row["id"], code, None, "gemini")
                done += 1
    return done


def name(code: str | None) -> str:
    return DIRECTIONS.get(code or "", "")


def parse(value: str) -> str:
    """«Завод», «завод» или «factory» → «factory»."""
    v = value.strip().lower()
    for code, ru in DIRECTIONS.items():
        if v in (code, ru.lower()) or ru.lower().startswith(v):
            return code
    raise ValueError("Нет такого направления. Есть: " + ", ".join(DIRECTIONS.values()))
