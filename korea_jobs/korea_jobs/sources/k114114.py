"""Парсер 114114korea.com (раздел «구인», вакансии).

Список:   https://114114korea.com/job_list.php?page=N&city1=&city2=&cate1=&cate2=&keyword=
Карточка: https://114114korea.com/job_view.php?idx=N

Фильтры передаются как на сайте, по-корейски: city1=서울, city2=구로구,
cate1=생산직 и т.д. Пустое значение — «все».
"""
from __future__ import annotations

import json
import re
from datetime import date
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup, Comment

from ..models import Job, ListItem

SOURCE = "114114korea"
BASE_URL = "https://114114korea.com/"

# Поля карточки, которые не сохраняем: персональные данные контактного лица
# (сайт прямо запрещает их распространение) и кнопки-заглушки.
SKIP_FACTS = {"대표자명", "채용담당자", "연락처"}

FACT_FIELDS = {
    "업체명": "company",
    "모집업종": "category",
    "근무시간": "work_hours",
    "급여일": "pay_day",
    "급여조건": "pay",
    "근무장소": "location",
    "경력": "experience",
    "성별": "gender",
    "연령": "age",
}

PAY_UNITS = {
    "시급": "HOUR",
    "일급": "DAY",
    "일당": "DAY",
    "주급": "WEEK",
    "월급": "MONTH",
    "연봉": "YEAR",
}

# Ключевые слова → тег (в базе теги корейские, русские названия — в translate/dictionary.py).
KEYWORD_TAGS = [
    (r"숙소|기숙사", "숙소제공"),
    (r"통근\s*(버스|차)", "통근버스"),
    (r"식대|식사\s*제공|중식\s*제공|석식", "식사제공"),
    (r"주급", "주급"),
    (r"일당|일급|당일\s*지급", "일당"),
    (r"가불", "가불가능"),
    (r"초보|신입\s*가능|무경험", "초보가능"),
    (r"4대\s*보험", "4대보험"),
    (r"정규직", "정규직"),
    (r"장기", "장기"),
    (r"단기|알바", "단기"),
    (r"야간", "야간"),
    (r"주간", "주간"),
    (r"2교대|3조\s*2교대|3교대", "교대근무"),
    (r"주\s*5일", "주5일"),
    (r"부부|동반", "부부가능"),
]
VISA_RE = re.compile(r"(?<![A-Za-z0-9])([CDEFGH])-?(\d{1,2})(?:-\d)?(?![0-9])")


def list_url(page: int = 1, city1: str = "", city2: str = "",
             cate1: str = "", cate2: str = "", keyword: str = "") -> str:
    params = {"bo_table": "job", "city1": city1, "city2": city2,
              "cate1": cate1, "cate2": cate2, "keyword": keyword, "page": page}
    return urljoin(BASE_URL, "job_list.php?" + urlencode(params))


def view_url(source_id: str | int) -> str:
    return urljoin(BASE_URL, f"job_view.php?idx={source_id}")


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _split_region_category(em_text: str) -> tuple[str | None, str | None]:
    """«(경기 안산시) - 생산직» → («경기 안산시», «생산직»)."""
    m = re.match(r"\(([^)]*)\)\s*-?\s*(.*)", _clean(em_text))
    if not m:
        return None, _clean(em_text) or None
    return _clean(m.group(1)) or None, _clean(m.group(2)) or None


def parse_list(html: str) -> list[ListItem]:
    soup = BeautifulSoup(html, "html.parser")
    items: dict[str, ListItem] = {}
    for a in soup.select('a[href*="job_view.php"]'):
        qs = parse_qs(urlsplit(a.get("href", "")).query)
        idx = (qs.get("idx") or [None])[0]
        if not idx or not idx.isdigit() or idx in items:
            continue
        li = a.find_parent("li")
        region = category = list_date = None
        if li is not None:
            em = li.find("em")
            if em:
                region, category = _split_region_category(em.get_text())
            t = li.select_one(".time")
            if t:
                list_date = _clean(t.get_text()) or None
        items[idx] = ListItem(
            source_id=idx,
            title=_clean(a.get_text()),
            url=view_url(idx),
            region=region,
            category=category,
            list_date=list_date,
        )
    return list(items.values())


def _description(node) -> str:
    for c in node.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for br in node.find_all("br"):
        br.replace_with("\n")
    text = node.get_text()
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in text.splitlines()]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    # Подпись сайта, добавляемая ко всем объявлениям
    text = re.sub(r"\s*114114korea에서 보았다고 말씀하세요\.?\s*$", "", text).strip()
    return text


def _json_ld(soup) -> dict:
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(s.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return data
    return {}


def parse_pay(text: str | None) -> tuple[int | None, str | None]:
    """«시급 10,320원» → (10320, 'HOUR'); «월급 300만원» → (3000000, 'MONTH')."""
    if not text:
        return None, None
    unit = next((u for k, u in PAY_UNITS.items() if k in text), None)
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(만)?\s*원?", text)
    if not m:
        return None, unit
    amount = float(m.group(1).replace(",", ""))
    if m.group(2):
        amount *= 10_000
    return int(amount), unit


def extract_tags(job: Job) -> list[str]:
    text = " ".join(filter(None, [job.title, job.description, job.work_hours]))
    tags: list[str] = []
    for pattern, tag in KEYWORD_TAGS:
        if re.search(pattern, text) and tag not in tags:
            tags.append(tag)
    for letter, num in VISA_RE.findall(text):
        visa = f"{letter}-{num}"
        if visa not in tags:
            tags.append(visa)
    if job.experience and job.experience != "무관":
        tags.append(f"경력 {job.experience}")
    if job.gender and job.gender not in ("무관", "남녀"):
        tags.append(job.gender)
    return tags


def parse_view(html: str, source_id: str | int, list_item: ListItem | None = None) -> Job:
    soup = BeautifulSoup(html, "html.parser")
    source_id = str(source_id)
    # На странице может быть и ПК-, и мобильная вёрстка: берём первую.
    root = soup.select_one(".detail-ui-page") or soup

    title = ""
    region = None
    h1 = root.select_one("h1.detail-ui-title, .article-title h1, h1")
    if h1:
        raw = _clean(h1.get_text())
        m = re.match(r"(.*?)\s*-\s*\(([^)]*)\)\s*$", raw)
        title, region = (m.group(1), _clean(m.group(2))) if m else (raw, None)

    posted_at = None
    for li in root.select(".article-meta li, .detail-ui-meta li"):
        m = re.search(r"등록일:\s*(\d{4})\.(\d{2})\.(\d{2})(?:\s+(\d{2}:\d{2}))?", li.get_text())
        if m:
            posted_at = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
            if m.group(4):
                posted_at += f"T{m.group(4)}"
            break

    job = Job(source=SOURCE, source_id=source_id, url=view_url(source_id), title=title)

    for row in root.select(".detail-ui-fact-row, .article-meta2 li"):
        label, sep, _ = row.get_text().partition(":")
        label = _clean(label)
        if not sep or not label or label in SKIP_FACTS:
            continue
        span = row.find("span")
        value = _clean(span.get_text()) if span else _clean(row.get_text().partition(":")[2])
        if not value:
            continue
        attr = FACT_FIELDS.get(label)
        if attr:
            if getattr(job, attr) is None:
                setattr(job, attr, value)
        else:
            job.extra.setdefault(label, value)

    desc = root.select_one(".pc-job-description-copy")
    if desc is None:
        # Запасной вариант (другая вёрстка): весь блок текста без служебных частей.
        desc = root.select_one(".detail-ui-copy")
        if desc is not None:
            for junk in desc.select("#contact-info, .crop_box, .custom-popup, h5, script, style"):
                junk.decompose()
    if desc is not None:
        job.description = _description(desc)

    ld = _json_ld(soup)
    if ld:
        job.title = job.title or _clean(ld.get("title"))
        if not posted_at and ld.get("datePosted"):
            posted_at = ld["datePosted"]
        job.valid_through = ld.get("validThrough") or None
        job.company = job.company or (ld.get("hiringOrganization") or {}).get("name")
        addr = (ld.get("jobLocation") or {}).get("address") or {}
        job.region1 = addr.get("addressRegion") or None
        job.region2 = addr.get("addressLocality") or None
        value = ((ld.get("baseSalary") or {}).get("value")) or {}
        if isinstance(value, dict) and value.get("value"):
            try:
                job.pay_amount = int(float(value["value"]))
            except (TypeError, ValueError):
                pass
            job.pay_unit = value.get("unitText") or None
        if not job.description and ld.get("description"):
            job.description = ld["description"]

    if list_item is not None:
        job.title = job.title or list_item.title
        region = region or list_item.region
        job.category = job.category or list_item.category

    job.region = region or " ".join(filter(None, [job.region1, job.region2])) or None
    if region and not job.region1:
        parts = region.split(maxsplit=1)
        job.region1 = parts[0]
        job.region2 = parts[1] if len(parts) > 1 else None

    if job.pay_amount is None:
        job.pay_amount, unit = parse_pay(job.pay)
        job.pay_unit = job.pay_unit or unit

    if not posted_at and list_item and list_item.list_date:
        m = re.match(r"(\d{2})-(\d{2})", list_item.list_date)
        if m:
            today = date.today()
            year = today.year - (1 if int(m.group(1)) > today.month else 0)
            posted_at = f"{year}-{m.group(1)}-{m.group(2)}"
    job.posted_at = posted_at

    job.tags = extract_tags(job)
    return job
