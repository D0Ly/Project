import asyncio
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from korea_jobs import autostart
from korea_jobs.config import load_settings
from korea_jobs.sources import k114114
from korea_jobs.storage import JobStore
from korea_jobs.translate import Translator
from tests.test_translate import FakeClient

VIEW_HTML = (Path(__file__).parent / "fixtures" / "view.html").read_text(encoding="utf-8")

try:
    import aiogram  # noqa: F401
    HAVE_AIOGRAM = True
except ImportError:
    HAVE_AIOGRAM = False


def make_store(tmp, places):
    db = str(Path(tmp) / "b.sqlite3")
    store = JobStore(db)
    for i, (r1, r2, direction) in enumerate(places, 1):
        job = k114114.parse_view(VIEW_HTML, i)
        job.region1, job.region2, job.region = r1, r2, f"{r1} {r2}"
        job.title = f"{job.title} {i}"
        store.save(job)
        store.set_direction(store.get("114114korea", str(i))["id"], direction, None, "rules")
    return store, db


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store, _ = make_store(self.tmp.name, [("경기", "안산시", "factory")] * 5)
        self.store.ready_backfill = False

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_daily_limit(self):
        client = FakeClient()
        tr = Translator(self.store, client, descriptions="eager")
        stats = tr.publish(3)
        self.assertEqual((stats["published"], stats["over_limit"]), (3, 2))
        self.assertEqual(len(client.calls), 1)                      # заголовки и описания одной пачкой
        ready = [r["source_id"] for r in self.store.latest(10, ready=True)]
        self.assertEqual(ready, ["5", "4", "3"])                    # самые свежие
        self.assertEqual(len(client.calls[0]), 4)                   # 3 заголовка + общее описание
        again = tr.publish(3)
        self.assertEqual((again["published"], again["over_limit"], again["texts"]), (0, 2, 0))
        self.assertEqual(len(client.calls), 1)                      # сверх лимита запросов нет
        self.assertEqual(tr.publish(0)["published"], 2)             # 0 — без ограничения

    def test_no_key_publishes_nothing(self):
        stats = Translator(self.store).publish(10)
        self.assertEqual((stats["published"], stats["waiting"]), (0, 5))

    def test_offline_provider_publishes_without_translation(self):
        tr = Translator(self.store)
        tr.offline = True
        self.assertEqual(tr.publish(2)["published"], 2)

    def test_backfill_existing_translations(self):
        client = FakeClient()
        Translator(self.store, client, descriptions="eager").translate_pending()
        self.store.ready_backfill = True
        stats = Translator(self.store, client, descriptions="eager").publish(1)
        self.assertEqual(stats["published"], 0)
        self.assertEqual(self.store.count_where(ready=True), 5)    # старые переводы видны сразу


class ConfigTest(unittest.TestCase):
    def test_bot_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.ini"
            path.write_text("[translate]\ndaily_jobs = 50\n[bot]\ntoken = 123:abc\n[schedule]\nevery_hours = 3\n",
                            encoding="utf-8")
            s = load_settings(path)
            self.assertEqual((s["daily_jobs"], s["bot_token"], s["every_hours"], s["pages"]),
                             ("50", "123:abc", "3", "2"))
            path.write_text("[translate]\ndaily_jobs = много\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_settings(path)


class AutostartTest(unittest.TestCase):
    def test_xml(self):
        settings = {"every_hours": "2", "pages": "3", "bot_token": "x"}
        out = autostart.tasks(Path(r"C:\Users\Я\korea_jobs"), Path(r"C:\Users\Я\korea_jobs\.venv\Scripts\pythonw.exe"),
                              settings, now=datetime(2026, 12, 16, 10, 0))
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        parser = ET.fromstring(out[autostart.PARSER_TASK].replace('encoding="UTF-16"', ""))
        self.assertEqual(parser.find(".//t:Interval", ns).text, "PT2H")
        self.assertEqual(parser.find(".//t:Arguments", ns).text, r"-m korea_jobs --pages 3 --log logs\parser.log")
        self.assertEqual(parser.find(".//t:WorkingDirectory", ns).text, r"C:\Users\Я\korea_jobs")
        self.assertEqual(parser.find(".//t:StartBoundary", ns).text, "2026-12-16T10:02:00")
        bot = ET.fromstring(out[autostart.BOT_TASK].replace('encoding="UTF-16"', ""))
        self.assertEqual(bot.find(".//t:Interval", ns).text, "PT5M")
        self.assertEqual(bot.find(".//t:ExecutionTimeLimit", ns).text, "PT0S")
        self.assertEqual(bot.find(".//t:MultipleInstancesPolicy", ns).text, "IgnoreNew")


@unittest.skipUnless(HAVE_AIOGRAM, "aiogram не установлен")
class BotTest(unittest.TestCase):
    def setUp(self):
        from korea_jobs.bot.app import JobsBot
        self.tmp = tempfile.TemporaryDirectory()
        self.store, self.db = make_store(self.tmp.name, [
            ("경기", "안산시", "factory"), ("경기도", "안산", "factory"), ("경기", "화성시", "shipyard"),
            ("서울", "구로구", "food"), ("경기", "안산시", "warehouse")])
        tr = Translator(self.store, FakeClient(), descriptions="eager")
        tr.publish(4)                                               # пятая (самая свежая) тоже в числе 4
        settings = load_settings(Path(self.tmp.name) / "нет.ini")
        self.bot = JobsBot(self.store, settings, self.db)
        self.sent = []

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def fake_bot(self):
        sent = self.sent

        class FakeBot:
            async def send_message(self, chat_id, text, **kw):
                sent.append((chat_id, text, kw.get("reply_markup")))
        return FakeBot()

    def buttons(self, markup):
        return [b.text for row in markup.inline_keyboard for b in row]

    def test_menus(self):
        from korea_jobs.bot.db import Filter
        text, kb = self.bot.regions_menu()
        self.assertEqual(self.buttons(kb), ["🇰🇷 Вся Корея (4)", "Кёнгидо (3)", "Сеул (1)"])
        text, kb = self.bot.cities_menu("경기")
        self.assertEqual(self.buttons(kb), ["Весь регион (3)", "Ансан (2)", "Хвасон (1)", "« Назад"])
        text, kb = self.bot.directions_menu(Filter("경기", "안산"))
        self.assertEqual(self.buttons(kb), ["Все направления (2)", "Завод (1)", "Склад (1)", "« Назад"])
        self.assertEqual(self.bot.data.label(Filter("경기", "안산", "factory")), "Кёнгидо, Ансан · Завод")

    def test_results_and_details(self):
        from korea_jobs.bot.db import Filter
        asyncio.run(self.bot.show_results(self.fake_bot(), 1, Filter("경기"), 0))
        self.assertIn("Найдено: 3", self.sent[0][1])
        cards = self.sent[1:4]
        self.assertTrue(all(c[1].startswith("<b>перевод") for c in cards), cards)
        self.assertIn("📍 Кёнгидо", cards[0][1])
        self.assertEqual(self.buttons(cards[0][2]), ["Подробнее", "Объявление ↗"])
        self.assertEqual(self.buttons(self.sent[-1][2]), ["🔔 Подписаться на новые", "🔎 Новый поиск"])
        self.sent.clear()
        job_id = self.store.get("114114korea", "5")["id"]
        asyncio.run(self.bot.send_details(self.fake_bot(), 1, job_id))
        text = "\n".join(t for _, t, _ in self.sent)
        self.assertIn("F-4", text)
        self.assertNotIn("не переведено", text)
        self.assertEqual(self.buttons(self.sent[-1][2]), ["Открыть объявление на сайте ↗"])

    def test_subscription_gets_only_new(self):
        from korea_jobs.bot.db import Filter
        data = self.bot.data
        self.assertEqual(data.subscribe(7, Filter("경기", "안산")), "added")
        self.assertEqual(data.subscribe(7, Filter("경기", "안산")), "exists")
        self.assertEqual(asyncio.run(self.bot.notify_once(self.fake_bot())), 0)
        # появилась новая переведённая вакансия в Ансане
        job = k114114.parse_view(VIEW_HTML, 99)
        job.region1, job.region2 = "경기", "안산시"
        self.store.save(job)
        Translator(self.store, FakeClient(), descriptions="eager").publish(0)
        self.assertEqual(asyncio.run(self.bot.notify_once(self.fake_bot())), 2)   # 99 и ранее отложенная 1
        self.assertIn("Новые вакансии: Кёнгидо, Ансан", self.sent[0][1])
        self.sent.clear()
        self.assertEqual(asyncio.run(self.bot.notify_once(self.fake_bot())), 0)
        sub = data.subscriptions(7)[0]
        self.assertTrue(data.unsubscribe(7, sub["id"]))

    def test_card_split(self):
        from korea_jobs.bot import cards
        parts = cards.split("строка\n" * 2000)
        self.assertTrue(all(len(p) <= cards.LIMIT for p in parts))
        self.assertEqual(sum(p.count("строка") for p in parts), 2000)
        self.assertEqual(cards.split("x" * 9000)[0], "x" * 4000)


if __name__ == "__main__":
    unittest.main()
