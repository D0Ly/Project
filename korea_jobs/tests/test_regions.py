import tempfile
import unittest
from pathlib import Path

from korea_jobs import regions
from korea_jobs.cli import main
from korea_jobs.sources import k114114
from korea_jobs.storage import JobStore

VIEW_HTML = (Path(__file__).parent / "fixtures" / "view.html").read_text(encoding="utf-8")


class RegionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "r.sqlite3")
        self.store = JobStore(self.db)
        places = [("경기", "안산시"), ("경기", "안산시"), ("경기", "화성시"), ("서울", "구로구"),
                  ("경기", "광주시"), ("광주", "북구"), ("충남", "천안시")]
        for i, (r1, r2) in enumerate(places, 1):
            job = k114114.parse_view(VIEW_HTML, i)
            job.region1, job.region2, job.region = r1, r2, f"{r1} {r2}"
            self.store.save(job)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_names(self):
        self.assertEqual(regions.names("경기", "안산시"), ("Кёнгидо", "Ансан"))
        self.assertEqual(regions.names("서울", "구로구"), ("Сеул", "Куро-гу"))
        self.assertEqual(regions.names("경기"), ("Кёнгидо", ""))

    def test_find(self):
        for query in ("Ансан", "ансан", "АНСАН", " ансан ", "안산", "안산시", "анс"):
            self.assertEqual(regions.find(self.store, query), [("경기", "안산시")], query)
        gyeonggi = {("경기", "안산시"), ("경기", "화성시"), ("경기", "광주시")}
        self.assertEqual(set(regions.find(self.store, "Кёнгидо")), gyeonggi)
        self.assertEqual(set(regions.find(self.store, "кенгидо")), gyeonggi)
        self.assertEqual(regions.find(self.store, "куро"), [("서울", "구로구")])
        # одно имя у города в Кёнгидо и у города-метрополии: показываем оба
        self.assertEqual(set(regions.find(self.store, "Кванджу")), {("경기", "광주시"), ("광주", "북구")})
        self.assertEqual(regions.find(self.store, "Марс"), [])

    def test_new_city_appears_and_spellings_merge(self):
        self.assertEqual(regions.find(self.store, "Пхёнтхэк"), [])
        spellings = [("경기", "평택시"), ("경기도", "평택"), ("경기", " 평택시 "), ("경기도", "평택시")]
        for i, (r1, r2) in enumerate(spellings, 100):
            job = k114114.parse_view(VIEW_HTML, i)
            job.region1, job.region2 = r1, r2
            self.store.save(job)
        found = regions.find_places(self.store, "Пхёнтхэк")
        self.assertEqual(len(found), 1)                              # один город, а не четыре
        self.assertEqual((found[0].region, found[0].city, found[0].count), ("Кёнгидо", "Пхёнтхэк", 4))
        rows = self.store.latest(50, places=regions.find(self.store, "пхентхэк"))
        self.assertEqual(sorted(r["source_id"] for r in rows), ["100", "101", "102", "103"])
        cities = dict(next(c for r, _, c in regions.summary(self.store) if r == "Кёнгидо"))
        self.assertEqual(cities["Пхёнтхэк"], 4)
        self.assertEqual(sum(1 for r, _, _ in regions.summary(self.store) if r == "Кёнгидо"), 1)

    def test_canonical(self):
        self.assertEqual(regions.canonical("경기도", "안산"), regions.canonical("경기", "안산시"))
        self.assertEqual(regions.canonical("서울특별시", "구로구"), ("서울", "구로"))
        self.assertEqual(regions.canonical("충청남도", "천안시 서북구"), ("충남", "천안 서북"))
        self.assertEqual(regions.canonical("전북특별자치도"), ("전북", ""))
        self.assertNotEqual(regions.canonical("경기", "광주시"), regions.canonical("광주", "북구"))

    def test_filter(self):
        ids = lambda rows: sorted(r["source_id"] for r in rows)
        self.assertEqual(ids(self.store.latest(50, places=[("경기", "안산시")])), ["1", "2"])
        self.assertEqual(ids(self.store.latest(50, places=[("경기", None)])), ["1", "2", "3", "5"])
        self.assertEqual(ids(self.store.latest(50, places=regions.find(self.store, "Кёнгидо"))), ["1", "2", "3", "5"])
        self.assertEqual(ids(self.store.latest(50, places=[("서울", None), ("충남", "천안시")])), ["4", "7"])
        self.assertEqual(self.store.latest(50, places=[]), [])
        self.assertEqual(ids(self.store.latest(50, "shipyard", [("경기", None)])), [])

    def test_summary(self):
        top = regions.summary(self.store)[0]
        self.assertEqual((top[0], top[1]), ("Кёнгидо", 4))
        self.assertEqual(top[2][0], ("Ансан", 2))

    def test_cli(self):
        cfg = str(Path(self.tmp.name) / "none.ini")
        self.assertEqual(main(["--db", self.db, "--config", cfg, "--regions"]), 0)
        self.assertEqual(main(["--db", self.db, "--config", cfg, "--region", "Ансан"]), 0)
        self.assertEqual(main(["--db", self.db, "--config", cfg, "--show", "5", "--region", "Марс"]), 1)
