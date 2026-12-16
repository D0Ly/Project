import json
import tempfile
import unittest
from pathlib import Path

from korea_jobs.cli import crawl, main
from korea_jobs.config import load_settings
from korea_jobs.sources import k114114
from korea_jobs.storage import JobStore
from korea_jobs.translate import Translator, dictionary, protect
from korea_jobs.translate.gemini import GeminiClient, QuotaError, TranslationError
from korea_jobs.translate.hangul import has_hangul, transliterate

FIX = Path(__file__).parent / "fixtures"
LIST_HTML = (FIX / "list.html").read_text(encoding="utf-8")
VIEW_HTML = (FIX / "view.html").read_text(encoding="utf-8")


class FakeClient:
    """Вместо Gemini: «переводит», оставляя защищённые куски на месте."""

    engine = "fake"

    def __init__(self, mangle=None):
        self.calls: list[list[str]] = []
        self.mangle = mangle

    def translate(self, texts):
        self.calls.append(list(texts))
        out = []
        for t in texts:
            segs = protect._SEG_RE.findall(t)
            ru = "\n".join("перевод " + " ".join(f"⟦{s}⟧" for s in protect._SEG_RE.findall(ln))
                           for ln in t.splitlines())
            out.append(self.mangle(ru) if self.mangle else ru)
        return out


class HangulTest(unittest.TestCase):
    def test_cities(self):
        pairs = {"안산": "Ансан", "평택": "Пхёнтхэк", "화성": "Хвасон", "인천": "Инчхон",
                 "광주": "Кванджу", "의정부": "Ыйджонбу", "강릉": "Каннын", "신림": "Силлим"}
        for ko, ru in pairs.items():
            self.assertEqual(transliterate(ko), ru)


class ProtectTest(unittest.TestCase):
    def segs(self, text):
        return protect.protect(text).segments

    def test_money(self):
        self.assertEqual(self.segs("시급 10,320원"), ["10 320 вон"])
        self.assertEqual(self.segs("월급 300만원 이상"), ["3 000 000 вон"])
        self.assertEqual(self.segs("250~300만원"), ["2 500 000–3 000 000 вон"])
        self.assertEqual(self.segs("1만5천원"), ["15 000 вон"])
        self.assertEqual(self.segs("월300만이상"), ["3 000 000 вон"])
        self.assertEqual(self.segs("５만원"), ["50 000 вон"])

    def test_money_without_unit(self):
        self.assertEqual(protect.protect("급여400이상 주야2교대").text,
                         "급여 ⟦4 000 000 вон⟧이상 ⟦посменно в 2 смены (дневная и ночная чередуются)⟧")
        self.assertEqual(self.segs("급여 350~400"), ["3 500 000–4 000 000 вон"])
        self.assertEqual(self.segs("월 300 보장"), ["3 000 000 вон"])
        self.assertEqual(self.segs("12월 300명 모집"), ["12", "300"])
        self.assertEqual(self.segs("월 200시간"), ["200"])
        self.assertEqual(self.segs("현대자동차 1차 협력업체"), ["поставщик первого уровня"])

    def test_number_written_as_word_is_fine(self):
        p = protect.protect("매월1회 휴무, 2명 모집")
        self.assertEqual(protect.restore("Первый выходной раз в месяц, нужны двое", p.segments)[1], [])
        self.assertTrue(protect.restore("Выходной, нужны люди", p.segments)[1])

    def test_phone_address_visa(self):
        self.assertEqual(self.segs("문의 010-1234-5678 / 031-123-4567"), ["010-1234-5678", "031-123-4567"])
        self.assertEqual(self.segs("경기도 안산시 단원구 산단로 123 2층"), ["경기도 안산시 단원구 산단로 123", "2"])
        self.assertEqual(self.segs("F4, H-2, E9 가능"), ["F-4", "H-2", "E-9"])
        self.assertEqual(self.segs("E1 설비"), ["1"])

    def test_jargon_with_numbers(self):
        self.assertEqual(self.segs("주야 2교대"), ["посменно в 2 смены (дневная и ночная чередуются)"])
        self.assertEqual(self.segs("3조2교대"), ["3 бригады на 2 смены (день, ночь и выходной по очереди)"])
        self.assertEqual(self.segs("4대보험, 주 5일"), ["4 вида обязательного страхования", "5 дней в неделю"])

    def test_every_digit_is_protected(self):
        text = "12월 20일까지 08:30~17:30, 3.3% 공제, 2명, 15만원, 010 1234 5678"
        masked = protect.protect(text).text
        self.assertNotRegex(protect._SEG_RE.sub("", masked), r"\d")

    def test_restore_ok(self):
        p = protect.protect("월급 300만원, 주 5일")
        clean, problems = protect.restore("Зарплата ⟦3 000 000 вон⟧, ⟦5 дней в неделю⟧", p.segments)
        self.assertEqual(problems, [])
        self.assertEqual(clean, "Зарплата 3 000 000 вон, 5 дней в неделю")

    def test_restore_detects_lost_changed_and_stray(self):
        p = protect.protect("월급 300만원, 문의 010-1234-5678")
        self.assertTrue(protect.restore("Зарплата ⟦3 000 000 вон⟧", p.segments)[1])
        self.assertTrue(protect.restore("⟦3 500 000 вон⟧ ⟦010-1234-5678⟧", p.segments)[1])
        self.assertTrue(protect.restore("⟦3 000 000 вон⟧ ⟦010-1234-5678⟧ и 2 смены", p.segments)[1])
        self.assertTrue(protect.restore("⟦3 000 000 вон⟧ ⟦010-1234-5678⟧ 문의", p.segments)[1])

    def test_dropped_brackets_with_intact_content_are_fine(self):
        p = protect.protect("주야 2교대, 4대보험")
        text = "посменно в 2 смены (дневная и ночная чередуются), ⟦4 вида обязательного страхования⟧"
        self.assertEqual(protect.restore(text, p.segments)[1], [])

    def test_korean_address_inside_marks_is_fine(self):
        p = protect.protect("근무지: 경기도 안산시 단원구 산단로 123")
        self.assertEqual(protect.restore("Место работы: ⟦경기도 안산시 단원구 산단로 123⟧", p.segments)[1], [])


class DictionaryTest(unittest.TestCase):
    def test_fields(self):
        cases = [
            (dictionary.region, "경기 안산시", "Кёнгидо, Ансан"),
            (dictionary.region, "서울 구로구", "Сеул, Куро-гу"),
            (dictionary.category, "생산직", "производство"),
            (dictionary.work_hours, "08:30 ~ 20:30", "08:30 – 20:30"),
            (dictionary.work_hours, "주야 2교대", "посменно в 2 смены (дневная и ночная чередуются)"),
            (dictionary.work_hours, "오전 9시 ~ 오후 6시 30분 (휴게 1시간)", "9:00 – 18:30 (перерыв 1 ч)"),
            (dictionary.experience, "무관", "не требуется"),
            (dictionary.experience, "경력 1년 이상", "опыт от 1 года"),
            (dictionary.gender, "남", "мужчины"),
            (dictionary.age, "40세 이하", "до 40 лет"),
            (dictionary.age, "20~50세", "20–50 лет"),
            (dictionary.age, "만 21세 이상", "от 21 года"),
        ]
        for fn, ko, ru in cases:
            self.assertEqual(fn(ko), (ru, True), ko)

    def test_pay(self):
        self.assertEqual(dictionary.pay("시급 10,320원"), ("10 320 вон в час", True))
        self.assertEqual(dictionary.pay("월급 300만원 이상"), ("от 3 000 000 вон в месяц", True))
        self.assertEqual(dictionary.pay("월급 250~300만원 (세전)"),
                         ("2 500 000–3 000 000 вон в месяц (до вычета налогов)", True))
        self.assertEqual(dictionary.pay("월급 협의"), ("по договорённости (оплата в месяц)", True))
        self.assertEqual(dictionary.pay(None, 2500000, "MONTH"), ("2 500 000 вон в месяц", True))

    def test_unknown_goes_to_machine(self):
        self.assertFalse(dictionary.category("뭔가새로운")[1])
        self.assertFalse(dictionary.work_hours("현장 상황에 따라 다름")[1])

    def test_tags(self):
        ru, ok = dictionary.tags(["숙소제공", "교대근무", "F-4", "경력 1년 이상", "남"])
        self.assertTrue(ok)
        self.assertEqual(ru, ["общежитие", "посменно", "F-4", "опыт: от 1 года", "мужчины"])


class TranslatorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = JobStore(Path(self.tmp.name) / "t.sqlite3")
        self.job = k114114.parse_view(VIEW_HTML, 915970)
        self.store.save(self.job)
        self.row = self.store.get(k114114.SOURCE, "915970")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_dictionary_only(self):
        ru = Translator(self.store).job_ru(self.row)
        self.assertEqual(ru["region"], "Кёнгидо, Ансан")
        self.assertEqual(ru["category"], "производство")
        self.assertEqual(ru["pay"], "10 320 вон в час")
        self.assertEqual(ru["work_hours"], "08:30 – 20:30")
        self.assertEqual((ru["experience"], ru["gender"], ru["age"]), ("не требуется", "мужчины", "до 40 лет"))
        self.assertFalse(any(has_hangul(t) for t in ru["tags"]), ru["tags"])
        self.assertEqual(ru["title"], self.row["title"])        # без переводчика остаётся оригинал
        self.assertEqual(ru["untranslated"], ["title"])
        self.assertIsNone(ru["description"])

    def test_titles_now_descriptions_lazily(self):
        client = FakeClient()
        tr = Translator(self.store, client, descriptions="lazy")
        stats = tr.translate_pending()
        self.assertEqual((stats["texts"], stats["translated"], stats["unverified"]), (1, 1, 0))
        self.assertEqual(len(client.calls), 1)
        self.assertIn("⟦8⟧", client.calls[0][0])                 # «8시간» в заголовке защищено
        ru = tr.job_ru(self.row, allow_machine=False)
        self.assertTrue(ru["title"].startswith("перевод"))
        self.assertEqual(ru["untranslated"], [])

        # описание: первый показ — запрос, второй — из кеша
        ru = tr.job_ru(self.row, with_description=True)
        self.assertEqual(len(client.calls), 2)
        for number in ("43", "F-4", "F-5", "F-6", "3 бригады на 2 смены (день, ночь и выходной по очереди)"):
            self.assertIn(number, ru["description"])
        self.assertNotIn("⟦", ru["description"])
        again = tr.job_ru(self.row, with_description=True)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(again["description"], ru["description"])
        self.assertEqual(tr.translate_pending()["texts"], 0)

    def test_eager_descriptions(self):
        client = FakeClient()
        stats = Translator(self.store, client, descriptions="eager").translate_pending()
        self.assertEqual(stats["texts"], 2)
        self.assertEqual(len(client.calls), 1)                   # заголовок и описание одной пачкой

    def test_number_check_retries_then_marks_unverified(self):
        client = FakeClient(mangle=lambda s: s.replace("⟦8⟧", "много"))
        tr = Translator(self.store, client)
        stats = tr.translate_pending()
        self.assertEqual(stats["unverified"], 1)
        self.assertEqual(len(client.calls), 2)                   # пачка + повтор отдельным запросом
        ru = tr.job_ru(self.row)
        self.assertEqual(ru["unverified"], ["title"])
        self.assertEqual(len(client.calls), 2)                   # повторно лимит не тратится

    def test_glued_lines_fail_the_check(self):
        client = FakeClient(mangle=lambda s: s.replace("\n", " "))
        tr = Translator(self.store, client)
        ru = tr.job_ru(self.row, with_description=True)
        self.assertEqual(ru["unverified"], ["description"])

    def test_quota_error_keeps_original(self):
        class Limited(FakeClient):
            def translate(self, texts):
                raise QuotaError("лимит")
        tr = Translator(self.store, Limited())
        with self.assertRaises(QuotaError):
            tr.translate_pending()
        ru = tr.job_ru(self.row, with_description=True)
        self.assertEqual(ru["title"], self.row["title"])
        self.assertEqual(ru["error"], "лимит")

    def test_crawl_translates_titles(self):
        class FakeHttp:
            def get_text(self, url):
                return LIST_HTML if "job_list" in url else VIEW_HTML
        store = JobStore(Path(self.tmp.name) / "c.sqlite3")
        try:
            client = FakeClient()
            crawl(store, FakeHttp(), pages=1, translator=Translator(store, client))
            self.assertEqual(store.count(), 2)
            self.assertEqual(len(client.calls), 1)
            self.assertGreaterEqual(store.count_translations(), 1)
        finally:
            store.close()


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses, self.requests = list(responses), []

    def post(self, url, headers=None, json=None, timeout=None):
        self.requests.append((url, headers, json))
        return self.responses.pop(0)


def _ok(texts):
    items = [{"id": i, "ru": t} for i, t in enumerate(texts, 1)]
    return FakeResponse(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(items)}]}}]})


class GeminiClientTest(unittest.TestCase):
    def client(self, responses):
        return GeminiClient("KEY", "m1", min_interval=0, session=FakeSession(responses))

    def test_request_and_response(self):
        c = self.client([_ok(["а", "б"])])
        self.assertEqual(c.translate(["가", "나"]), ["а", "б"])
        url, headers, payload = c.session.requests[0]
        self.assertTrue(url.endswith("/models/m1:generateContent"))
        self.assertEqual(headers["x-goog-api-key"], "KEY")
        self.assertNotIn("KEY", url)
        self.assertEqual(json.loads(payload["contents"][0]["parts"][0]["text"]),
                         [{"id": 1, "ko": "가"}, {"id": 2, "ko": "나"}])
        self.assertIn("퇴직금", payload["systemInstruction"]["parts"][0]["text"])

    def test_skipped_item_is_none(self):
        self.assertEqual(self.client([_ok(["а"])]).translate(["가", "나"]), ["а", None])

    def test_quota(self):
        body = {"error": {"message": "quota", "details": [{"retryDelay": "3600s"}]}}
        with self.assertRaises(QuotaError):
            self.client([FakeResponse(429, body)]).translate(["가"])

    def test_next_model_when_first_is_busy(self):
        busy = FakeResponse(503, {"error": {"message": "high demand"}})
        c = GeminiClient("KEY", "m1, m2", min_interval=0, retries=1, session=FakeSession([busy, _ok(["а"])]))
        self.assertEqual(c.translate(["가"]), ["а"])
        self.assertTrue(c.session.requests[1][0].endswith("/models/m2:generateContent"))
        self.assertEqual(c.model, "m2")

    def test_bad_key_and_model(self):
        with self.assertRaisesRegex(TranslationError, "ключ"):
            self.client([FakeResponse(400, {"error": {"message": "API key not valid"}})]).translate(["가"])
        with self.assertRaisesRegex(TranslationError, "gemini_model"):
            self.client([FakeResponse(404, {"error": {"message": "not found"}})]).translate(["가"])


class ConfigAndCliTest(unittest.TestCase):
    def test_settings_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.ini"
            path.write_text("﻿[translate]\ngemini_api_key = abc ; мой ключ\ndescriptions = eager\n",
                            encoding="utf-8")
            s = load_settings(path)
            self.assertEqual((s["gemini_api_key"], s["descriptions"]), ("abc", "eager"))
            path.write_text("[translate]\ndescriptions = sometimes\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_settings(path)
            self.assertEqual(load_settings(Path(tmp) / "нет.ini")["descriptions"], "eager")

    def test_show_without_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "s.sqlite3")
            store = JobStore(db)
            store.save(k114114.parse_view(VIEW_HTML, 915970))
            store.close()
            cfg = str(Path(tmp) / "none.ini")
            self.assertEqual(main(["--db", db, "--config", cfg, "--show"]), 0)
            self.assertEqual(main(["--db", db, "--config", cfg, "--job", "915970"]), 0)
            self.assertEqual(main(["--db", db, "--config", cfg, "--job", "1"]), 1)


if __name__ == "__main__":
    unittest.main()
