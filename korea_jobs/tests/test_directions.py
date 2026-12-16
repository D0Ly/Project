import sqlite3
import tempfile
import unittest
from pathlib import Path

from korea_jobs import directions
from korea_jobs.cli import main
from korea_jobs.sources import k114114
from korea_jobs.storage import JobStore
from korea_jobs.translate import Translator

VIEW_HTML = (Path(__file__).parent / "fixtures" / "view.html").read_text(encoding="utf-8")


class RulesTest(unittest.TestCase):
    def test_titles(self):
        cases = [
            ("성환 급여400이상 주야2교대 육안.외관검사 여자모집 남자모집", "생산직", "factory"),
            ("거제 조선소 용접사 취부사 모집 일당 20만", "생산직", "shipyard"),
            ("목포 삼호 족장 조공 구함", "건설직", "shipyard"),
            ("조선족 환영 식당 주방 이모님", "서비스직", "food"),
            ("완도 전복 양식장 선원 구합니다", "기타", "sea"),
            ("김공장 남녀 숙식제공", "생산직", "sea"),
            ("딸기 하우스 수확 부부 환영", "기타", "fields"),
            ("양돈농장 관리자 숙식", "기타", "livestock"),
            ("아파트 현장 철근 조공 일당 16", "건설직", "construction"),
            ("쿠팡 물류센터 야간 상하차", "서비스직", "warehouse"),
            ("모텔 청소 부부팀", "서비스직", "lodging"),
            ("입주 가사도우미 간병", "서비스직", "cleaning"),
            ("지게차 기사 구함", "운전직", "driving"),
            ("러시아어 통역 사무직", "사무직", "other"),
            ("자동차부품 조립 통근버스", "생산직", "factory"),
        ]
        for title, category, expected in cases:
            self.assertEqual(directions.classify(title, category)[0], expected, title)

    def test_words_inside_other_words(self):
        # «장판» внутри «매장판매», «홀» в «홀검사», «타일» в «스타일»
        self.assertEqual(directions.classify("[[매장판매.관리.급구함", "판매"), ("other", None))
        self.assertEqual(directions.classify("PCB 홀검사 사원 모집", "생산직"), ("factory", None))
        self.assertEqual(directions.classify("헤어 스타일리스트 모집", "미용")[0], "other")
        self.assertEqual(directions.classify("식당 홀 직원 구함", "서비스직")[0], "food")

    def test_cases_from_live_data(self):
        cases = [
            ("35세이하/월400이상/F비자만/자동차브레이크자동화공장/제전복/2교대", "생산직", "factory"),
            ("남동,서구,미추홀구,김포,부평/30개이상의업무/주간,교대,입식,좌식", "생산직", "factory"),
            ("화장품 용기 제조 및 해산물 밀키트 제조 여사원 모집", "생산직", "factory"),
            ("월 450만원 기사 모집", "물류", "driving"),
            ("공덕 양꼬치집 주방보조380 홀서빙380.알바 구합니다", "외식·식음료", "food"),
            ("급급급 거제 조선소 초보가능 일자리 포설 결선", "생산직", "shipyard"),
            ("일급최대23만원/익일지급/송도 물류센터 상하차 알바모집", "생산직", "warehouse"),
            ("상조영업 및 TM 영업 모집", "상담·영업", "other"),
        ]
        for title, category, expected in cases:
            self.assertEqual(directions.classify(title, category)[0], expected, title)

    def test_rules_change_reclassifies_existing_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = JobStore(Path(tmp) / "v.sqlite3")
            try:
                job = k114114.parse_view(VIEW_HTML, 1)
                job.title, job.category = "조선소 용접", "생산직"
                store.save(job)
                directions.classify_rules(store)
                row = store.get(k114114.SOURCE, "1")
                store.set_direction(row["id"], "food", None, "rules")      # разметка старыми правилами
                self.assertEqual(directions.classify_rules(store), 0)       # правила те же: не трогаем
                store.conn.execute("PRAGMA user_version = 1")
                self.assertEqual(directions.classify_rules(store), 1)
                self.assertEqual(store.get(k114114.SOURCE, "1")["direction"], "shipyard")
            finally:
                store.close()

    def test_second_direction(self):
        self.assertEqual(directions.classify("거제 조선소 용접사 모집", "생산직"), ("shipyard", "factory"))
        self.assertEqual(directions.classify("양돈농장 관리자", "기타"), ("livestock", None))

    def test_description_only_when_title_is_silent(self):
        self.assertEqual(directions.classify("남녀 구함 숙식 월 300", "서비스직", "모텔 객실 청소 업무")[0], "lodging")
        # столовая и уборка общежития в описании не делают завод общепитом
        self.assertEqual(directions.classify("자동차부품 조립", "생산직", "구내식당 있음, 기숙사 청소")[0], "factory")
        self.assertEqual(directions.classify("급구 월400", "기타", "아무나"), (None, None))

    def test_parse(self):
        self.assertEqual(directions.parse("Завод"), "factory")
        self.assertEqual(directions.parse("кораб"), "shipyard")
        self.assertEqual(directions.parse("sea"), "sea")
        with self.assertRaises(ValueError):
            directions.parse("космос")


class FakeClassifier:
    engine = "fake"

    def __init__(self):
        self.calls = []

    def classify(self, texts, options):
        self.calls.append(texts)
        return ["cleaning"] * len(texts)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "d.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def _job(self, idx, title, category="기타", description=""):
        job = k114114.parse_view(VIEW_HTML, idx)
        job.title, job.category, job.description = title, category, description
        return job

    def test_old_database_gets_new_columns(self):
        store = JobStore(self.db)
        store.save(self._job(1, "조선소 용접"))
        store.close()
        conn = sqlite3.connect(self.db)
        conn.execute("DROP INDEX idx_jobs_direction")
        for column in ("direction", "direction2", "direction_source"):
            conn.execute(f"ALTER TABLE jobs DROP COLUMN {column}")
        conn.commit()
        conn.close()
        store = JobStore(self.db)                      # как база, созданная на этапе 1
        try:
            self.assertEqual(directions.classify_rules(store), 1)
            row = store.get(k114114.SOURCE, "1")
            self.assertEqual((row["direction"], row["direction_source"]), ("shipyard", "rules"))
            self.assertEqual(Translator(store).job_ru(row)["direction"], "Корабелка")
        finally:
            store.close()

    def test_gemini_only_for_undecided(self):
        store = JobStore(self.db)
        try:
            store.save(self._job(1, "조선소 용접"))
            store.save(self._job(2, "급구 월400"))
            directions.classify_rules(store)
            self.assertEqual(store.get(k114114.SOURCE, "2")["direction"], "other")
            client = FakeClassifier()
            self.assertEqual(directions.classify_pending(store, client), 1)
            self.assertEqual(len(client.calls[0]), 1)
            row = store.get(k114114.SOURCE, "2")
            self.assertEqual((row["direction"], row["direction_source"]), ("cleaning", "gemini"))
            self.assertEqual(directions.classify_pending(store, client), 0)   # второй раз не спрашиваем
            directions.classify_rules(store, all_rows=True)                   # ответ Gemini не затирается
            self.assertEqual(store.get(k114114.SOURCE, "2")["direction"], "cleaning")
            self.assertEqual([r["source_id"] for r in store.latest(10, "shipyard")], ["1"])
            self.assertEqual(store.direction_counts(), {"shipyard": 1, "cleaning": 1})
        finally:
            store.close()

    def test_cli(self):
        store = JobStore(self.db)
        store.save(self._job(1, "조선소 용접"))
        store.close()
        cfg = str(Path(self.tmp.name) / "none.ini")
        self.assertEqual(main(["--db", self.db, "--config", cfg, "--directions"]), 0)
        self.assertEqual(main(["--db", self.db, "--config", cfg, "--show", "--direction", "Корабелка"]), 0)
        self.assertEqual(main(["--db", self.db, "--config", cfg, "--show", "--direction", "космос"]), 2)
