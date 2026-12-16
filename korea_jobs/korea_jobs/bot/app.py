"""Telegram-бот: поиск вакансий по региону, городу и направлению, подписки.

Работает через long polling: белый IP, домен и открытые порты не нужны.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.types import BotCommand, CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..directions import DIRECTIONS
from ..storage import JobStore
from ..translate import Translator, TranslationError, build_translator
from . import cards
from .db import BotStore, Filter, filter_of

log = logging.getLogger(__name__)

PAGE = 5            # вакансий за один показ
NOTIFY_PAGE = 5     # вакансий в одном уведомлении по подписке
MAX_BUTTONS = 90    # Telegram допускает около 100 кнопок под сообщением


class Pick(CallbackData, prefix="p"):
    """Шаг выбора фильтра. step: r — регионы, c — города, d — направления,
    s — показать вакансии (в том же сообщении), a — показать в новом сообщении."""
    step: str
    r: str = ""
    c: str = ""
    d: str = ""
    o: int = 0


class JobCb(CallbackData, prefix="j"):
    id: int


class SubCb(CallbackData, prefix="s"):
    act: str            # add | del
    id: int = 0
    r: str = ""
    c: str = ""
    d: str = ""


HELP = (
    "Я показываю вакансии в Корее с переводом на русский.\n\n"
    "/start — найти вакансии: регион, город, направление\n"
    "/subs — мои подписки на новые вакансии\n"
    "/help — эта справка\n\n"
    "После поиска нажмите «🔔 Подписаться», и я буду присылать новые вакансии "
    "по этим условиям, как только они появятся.\n\n"
    "Телефоны и подробности есть в полном описании (кнопка «Подробнее») "
    "и в оригинальном объявлении на сайте."
)


def _add(kb: InlineKeyboardBuilder, text: str, data: CallbackData) -> bool:
    """Добавить кнопку; если данные длиннее 64 байт (редкое длинное название), пропустить."""
    try:
        kb.button(text=text, callback_data=data.pack())
        return True
    except ValueError:
        log.warning("Кнопка «%s» не поместилась в callback_data", text)
        return False


def _pairs(n: int) -> list[int]:
    """Раскладка кнопок: первая во всю ширину, n штук по две в ряд, «Назад» отдельно."""
    return [1] + [2] * (n // 2) + [1] * (n % 2) + [1]


class JobsBot:
    def __init__(self, store: JobStore, settings: dict[str, str], db_path: str) -> None:
        self.store = store
        self.settings = settings
        self.db_path = db_path
        self.data = BotStore(store, fresh_days=int(float(settings["fresh_days"])))
        self.translator: Translator = build_translator(store, settings)
        self.router = Router()
        self._register()

    # ---------- клавиатуры ----------

    def regions_menu(self) -> tuple[str, InlineKeyboardMarkup]:
        region_places, _ = self.data.places()
        total = sum(p.count for p in region_places.values())
        kb = InlineKeyboardBuilder()
        _add(kb, f"🇰🇷 Вся Корея ({total})", Pick(step="d"))
        for key, place in sorted(region_places.items(), key=lambda kv: -kv[1].count)[:MAX_BUTTONS]:
            _add(kb, f"{place.region} ({place.count})", Pick(step="c", r=key))
        kb.adjust(1, 2)
        if not total:
            return ("Вакансий пока нет: парсер ещё не выгрузил и не перевёл ни одной. "
                    "Загляните чуть позже."), kb.as_markup()
        return "Где ищете работу? Выберите регион:", kb.as_markup()

    def cities_menu(self, region: str) -> tuple[str, InlineKeyboardMarkup]:
        region_places, city_places = self.data.places()
        place = region_places.get(region)
        kb = InlineKeyboardBuilder()
        _add(kb, f"Весь регион ({place.count if place else 0})", Pick(step="d", r=region))
        cities = sorted(((k2, p) for (k1, k2), p in city_places.items() if k1 == region),
                        key=lambda kv: -kv[1].count)
        for key, city in cities[:MAX_BUTTONS]:
            _add(kb, f"{city.city} ({city.count})", Pick(step="c2", r=region, c=key))
        _add(kb, "« Назад", Pick(step="r"))
        kb.adjust(*_pairs(len(cities[:MAX_BUTTONS])))
        name = place.region if place else region
        return f"{name}: выберите город или весь регион:", kb.as_markup()

    def directions_menu(self, f: Filter) -> tuple[str, InlineKeyboardMarkup]:
        counts = self.data.direction_counts(f)
        total = self.data.count(Filter(f.region, f.city))
        kb = InlineKeyboardBuilder()
        _add(kb, f"Все направления ({total})", Pick(step="s", r=f.region, c=f.city))
        shown = 0
        for code, ru in DIRECTIONS.items():
            if counts.get(code):
                _add(kb, f"{ru} ({counts[code]})", Pick(step="s", r=f.region, c=f.city, d=code))
                shown += 1
        back = Pick(step="c", r=f.region) if f.region else Pick(step="r")
        _add(kb, "« Назад", back)
        kb.adjust(*_pairs(shown))
        where = self.data.label(f).split(" · ")[0]
        return f"{where}: какая работа интересует?", kb.as_markup()

    def nav_menu(self, f: Filter, offset: int, total: int) -> InlineKeyboardMarkup:
        kb = InlineKeyboardBuilder()
        if offset < total:
            _add(kb, f"Ещё ▶ ({total - offset})", Pick(step="a", r=f.region, c=f.city, d=f.direction, o=offset))
        _add(kb, "🔔 Подписаться на новые", SubCb(act="add", r=f.region, c=f.city, d=f.direction))
        _add(kb, "🔎 Новый поиск", Pick(step="r"))
        kb.adjust(1)
        return kb.as_markup()

    def job_buttons(self, row) -> InlineKeyboardMarkup:
        kb = InlineKeyboardBuilder()
        kb.button(text="Подробнее", callback_data=JobCb(id=row["id"]).pack())
        kb.button(text="Объявление ↗", url=row["url"])
        return kb.as_markup()

    # ---------- отправка ----------

    def ru(self, row, *, full: bool = False) -> dict[str, Any]:
        return self.translator.job_ru(row, with_description=full, allow_machine=False)

    async def send_cards(self, bot: Bot, chat_id: int, rows) -> None:
        for row in rows:
            await safe_send(bot, chat_id, cards.card(row, self.ru(row)), reply_markup=self.job_buttons(row))

    async def show_results(self, bot: Bot, chat_id: int, f: Filter, offset: int,
                           header_message: Message | None = None) -> None:
        total = self.data.count(f)
        label = self.data.label(f)
        if not total:
            text = f"🔎 {label}\nСейчас таких вакансий нет. Можно подписаться, и я пришлю, когда появятся."
        else:
            text = f"🔎 {label}\nНайдено: {total}. Показываю {offset + 1}–{min(offset + PAGE, total)}."
        if header_message is not None:
            await safe_edit(header_message, text)
        else:
            await safe_send(bot, chat_id, text)
        rows = self.data.jobs(f, PAGE, offset)
        await self.send_cards(bot, chat_id, rows)
        await safe_send(bot, chat_id, "Что дальше?", reply_markup=self.nav_menu(f, offset + len(rows), total))

    async def send_details(self, bot: Bot, chat_id: int, job_id: int) -> None:
        row = self.store.get_by_id(job_id)
        if row is None:
            await safe_send(bot, chat_id, "Эта вакансия уже удалена из базы.")
            return
        ru = self.ru(row, full=True)
        if "description" in ru["untranslated"] and self.translator.client is not None:
            # Описание ещё не переведено (режим lazy или лимит): пробуем перевести сейчас,
            # в отдельном потоке и со своим соединением с базой, чтобы бот не замирал.
            await asyncio.to_thread(_translate_description, self.db_path, self.settings, job_id)
            ru = self.ru(row, full=True)
        parts = cards.details(row, ru)
        kb = InlineKeyboardBuilder()
        kb.button(text="Открыть объявление на сайте ↗", url=row["url"])
        for i, part in enumerate(parts):
            await safe_send(bot, chat_id, part, reply_markup=kb.as_markup() if i == len(parts) - 1 else None)

    # ---------- обработчики ----------

    def _register(self) -> None:
        r = self.router

        @r.message(CommandStart())
        @r.message(Command("search"))
        async def start(message: Message) -> None:
            self.data.seen_user(message.chat.id, message.from_user.full_name if message.from_user else None)
            text, kb = self.regions_menu()
            await message.answer(text, reply_markup=kb)

        @r.message(Command("help"))
        async def help_(message: Message) -> None:
            await message.answer(HELP)

        @r.message(Command("subs"))
        async def subs(message: Message) -> None:
            text, kb = self.subs_menu(message.chat.id)
            await message.answer(text, reply_markup=kb)

        @r.callback_query(Pick.filter())
        async def pick(query: CallbackQuery, callback_data: Pick, bot: Bot) -> None:
            await query.answer()
            msg = query.message
            if not isinstance(msg, Message):
                return
            d = callback_data
            f = Filter(d.r, d.c, d.d)
            if d.step == "r":
                await safe_edit(msg, *self.regions_menu())
            elif d.step == "c":
                await safe_edit(msg, *self.cities_menu(d.r))
            elif d.step in ("c2", "d"):
                await safe_edit(msg, *self.directions_menu(f))
            elif d.step == "s":
                await self.show_results(bot, msg.chat.id, f, d.o, header_message=msg)
            elif d.step == "a":
                await safe_edit_markup(msg)   # убрать кнопки у прошлого «Что дальше?»
                await self.show_results(bot, msg.chat.id, f, d.o)

        @r.callback_query(JobCb.filter())
        async def job(query: CallbackQuery, callback_data: JobCb, bot: Bot) -> None:
            await query.answer("Открываю…")
            if query.message:
                await self.send_details(bot, query.message.chat.id, callback_data.id)

        @r.callback_query(SubCb.filter())
        async def sub(query: CallbackQuery, callback_data: SubCb) -> None:
            msg = query.message
            if not isinstance(msg, Message):
                await query.answer()
                return
            if callback_data.act == "add":
                f = Filter(callback_data.r, callback_data.c, callback_data.d)
                result = self.data.subscribe(msg.chat.id, f)
                label = self.data.label(f)
                answer = {
                    "added": f"🔔 Подписка оформлена: {label}. Новые вакансии пришлю сюда.",
                    "exists": f"Вы уже подписаны: {label}.",
                    "limit": "У вас уже 10 подписок. Удалите лишние в /subs.",
                }[result]
                await query.answer()
                await msg.answer(answer + "\nВсе подписки: /subs")
            elif callback_data.act == "del":
                ok = self.data.unsubscribe(msg.chat.id, callback_data.id)
                await query.answer("Подписка удалена" if ok else "Её уже нет")
                await safe_edit(msg, *self.subs_menu(msg.chat.id))

        @r.message(F.text)
        async def other(message: Message) -> None:
            text, kb = self.regions_menu()
            await message.answer("Выберите кнопками, что ищете. " + text, reply_markup=kb)

    def subs_menu(self, chat_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
        subs = self.data.subscriptions(chat_id)
        if not subs:
            return ("Подписок пока нет. Найдите вакансии через /start и нажмите «🔔 Подписаться на новые».",
                    None)
        kb = InlineKeyboardBuilder()
        lines = ["Ваши подписки (новые вакансии приходят сами):"]
        for i, s in enumerate(subs, 1):
            lines.append(f"{i}. {self.data.label(filter_of(s))}")
            kb.button(text=f"❌ Удалить {i}", callback_data=SubCb(act="del", id=s["id"]).pack())
        kb.adjust(3)
        return "\n".join(lines), kb.as_markup()

    # ---------- рассылка по подпискам ----------

    async def notify_once(self, bot: Bot) -> int:
        sent = 0
        for s in self.data.subscriptions():
            rows, total, cursor = self.data.new_for(s, NOTIFY_PAGE)
            if not rows:
                continue
            f = filter_of(s)
            try:
                await safe_send(bot, s["chat_id"], f"🔔 Новые вакансии: {self.data.label(f)} — {total}",
                                raise_forbidden=True)
                await self.send_cards(bot, s["chat_id"], rows)
                if total > len(rows):
                    kb = InlineKeyboardBuilder()
                    _add(kb, f"Показать все ({total})", Pick(step="a", r=f.region, c=f.city, d=f.direction))
                    await safe_send(bot, s["chat_id"], f"И ещё {total - len(rows)}.", reply_markup=kb.as_markup())
            except TelegramForbiddenError:
                log.info("Чат %s заблокировал бота, подписки удалены", s["chat_id"])
                self.data.drop_chat(s["chat_id"])
                continue
            self.data.move_cursor(s["id"], cursor)
            sent += len(rows)
        return sent

    async def notify_loop(self, bot: Bot) -> None:
        minutes = max(1.0, float(self.settings["notify_minutes"]))
        while True:
            try:
                sent = await self.notify_once(bot)
                if sent:
                    log.info("По подпискам отправлено вакансий: %d", sent)
            except Exception:  # рассылка не должна ронять бота
                log.exception("Ошибка рассылки по подпискам")
            await asyncio.sleep(minutes * 60)


async def safe_send(bot: Bot, chat_id: int, text: str, *, raise_forbidden: bool = False, **kw) -> None:
    for _ in range(3):
        try:
            await bot.send_message(chat_id, text, **kw)
            await asyncio.sleep(0.05)   # не упираться в лимит Telegram на частоту сообщений
            return
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after + 1)
        except TelegramForbiddenError:
            if raise_forbidden:
                raise
            return
        except TelegramBadRequest as exc:
            log.warning("Сообщение не отправлено: %s", exc)
            return


async def safe_edit(message: Message, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            await message.answer(text, reply_markup=reply_markup)


async def safe_edit_markup(message: Message) -> None:
    try:
        await message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass


def _translate_description(db_path: str, settings: dict[str, str], job_id: int) -> None:
    store = JobStore(db_path)
    try:
        row = store.get_by_id(job_id)
        if row is not None:
            build_translator(store, settings).job_ru(row, with_description=True)
    except TranslationError as exc:
        log.warning("Описание %s не переведено: %s", job_id, exc)
    finally:
        store.close()


async def run(settings: dict[str, str], db_path: str) -> None:
    store = JobStore(db_path)
    jobs_bot = JobsBot(store, settings, db_path)
    bot = Bot(settings["bot_token"], default=DefaultBotProperties(
        parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    dp = Dispatcher()
    dp.include_router(jobs_bot.router)
    me = await bot.get_me()
    log.info("Бот @%s запущен, база %s, пользователей %d", me.username, db_path, jobs_bot.data.user_count())
    await bot.set_my_commands([
        BotCommand(command="start", description="Найти вакансии"),
        BotCommand(command="subs", description="Мои подписки"),
        BotCommand(command="help", description="Справка"),
    ])
    notifier = asyncio.create_task(jobs_bot.notify_loop(bot))
    try:
        await dp.start_polling(bot, handle_signals=False)
    finally:
        notifier.cancel()
        await bot.session.close()
        store.close()
