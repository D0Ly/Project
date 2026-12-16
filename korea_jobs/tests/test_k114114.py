import tempfile
import unittest
from pathlib import Path

from korea_jobs.cli import crawl
from korea_jobs.sources import k114114
from korea_jobs.storage import JobStore

FIX = Path(__file__).parent / "fixtures"
LIST_HTML = (FIX / "list.html").read_text(encoding="utf-8")
VIEW_HTML = (FIX / "view.html").read_text(encoding="utf-8")


class ParseListTest(unittest.TestCase):
    def test_items(self):
        items = k114114.parse_list(LIST_HTML)
        self.assertEqual([i.source_id for i in items], ["915970", "883225"])
        first = items[0]
        self.assertEqual(first.region, "경기 안산시")
        self.assertEqual(first.category, "생산직")
        self.assertEqual(first.list_date, "12-16")
        self.assertEqual(first.url, "https://114114korea.com/job_view.php?idx=915970")
        self.assertTrue(first.title.startswith("[PCB CNC] 반월공단"))

    def test_list_url(self):
        url = k114114.list_url(page=2, city1="경기", cate1="생산직")
        self.assertIn("job_list.php?", url)
        self.assertIn("page=2", url)
        self.assertIn("city1=%EA%B2%BD%EA%B8%B0", url)


class ParseViewTest(unittest.TestCase):
    def setUp(self):
        self.job = k114114.parse_view(VIEW_HTML, 915970)

    def test_fields(self):
        j = self.job
        self.assertEqual(j.title, "[PCB CNC] 반월공단 매주 주급 가불 OK 야간 심야 8시간 보장 신입가능")
        self.assertEqual(j.region, "경기 안산시")
        self.assertEqual((j.region1, j.region2), ("경기", "안산시"))
        self.assertEqual(j.category, "생산직")
        self.assertEqual(j.pay, "시급 10,320원")
        self.assertEqual((j.pay_amount, j.pay_unit), (10320, "HOUR"))
        self.assertEqual(j.company, "주식회사 에이스워크")
        self.assertEqual(j.work_hours, "08:30 ~ 20:30")
        self.assertEqual(j.location, "경기 안산시 반월공단 내")
        self.assertEqual((j.experience, j.gender, j.age), ("무관", "남", "40세 이하"))
        self.assertEqual(j.posted_at, "2026-12-16T18:30")
        self.assertEqual(j.valid_through, "2027-01-15")
        self.assertEqual(j.url, "https://114114korea.com/job_view.php?idx=915970")

    def test_description_clean(self):
        d = self.job.description
        self.assertTrue(d.startswith("[모집 부서]"))
        self.assertNotIn("служебный", d)
        self.assertNotIn("114114korea에서", d)
        self.assertNotIn("\n\n\n", d)

    def test_no_contact_person(self):
        self.assertNotIn("홍길동", repr(self.job))
        self.assertEqual(self.job.extra, {})

    def test_tags(self):
        for tag in ("F-4", "F-5", "F-6", "주급", "가불가능", "야간", "교대근무", "초보가능", "남"):
            self.assertIn(tag, self.job.tags)

    def test_parse_pay(self):
        self.assertEqual(k114114.parse_pay("월급 3,400,000원"), (3400000, "MONTH"))
        self.assertEqual(k114114.parse_pay("월급 300만원"), (3000000, "MONTH"))
        self.assertEqual(k114114.parse_pay("일급 130,000원"), (130000, "DAY"))
        self.assertEqual(k114114.parse_pay("협의"), (None, None))


class FakeHttp:
    def __init__(self):
        self.calls = []

    def get_text(self, url):
        self.calls.append(url)
        if "job_list.php" in url:
            return LIST_HTML if "page=1" in url else "<html></html>"
        return VIEW_HTML


class StoreAndCrawlTest(unittest.TestCase):
    def test_no_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = JobStore(Path(tmp) / "jobs.sqlite3")
            http = FakeHttp()
            s1 = crawl(store, http, pages=3)
            self.assertEqual((s1["new"], s1["skipped"], s1["pages"]), (2, 0, 2))
            self.assertEqual(store.count(), 2)

            views_before = sum("job_view" in u for u in http.calls)
            s2 = crawl(store, http, pages=1)
            self.assertEqual((s2["new"], s2["skipped"]), (0, 2))
            self.assertEqual(store.count(), 2)
            # повторный обход не дёргает карточки уже известных вакансий
            self.assertEqual(sum("job_view" in u for u in http.calls), views_before)

            s3 = crawl(store, http, pages=1, refresh=True)
            self.assertEqual((s3["new"], s3["updated"]), (0, 2))
            self.assertEqual(store.count(), 2)
            row = store.latest(1)[0]
            self.assertIn("F-4", row["tags"])
            store.close()


if __name__ == "__main__":
    unittest.main()
