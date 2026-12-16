"""Окремий Telegram-бот для закупівель.

Команди:
  /inventory, кнопка «📋 Інвентаризація» — підрахунок залишків по позиціях (stocktake_bot.py)
  /stock  — рекомендований залишок по ключових товарах (розпив + пакування)
  /start, /help — довідка
  /whoami — chat_id
"""
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message

from src.config import settings
from src.telegram_bot.stocktake_bot import MENU as STOCKTAKE_MENU, router as stocktake_router
from src.purchasing.stock import (
    compute_recommended_stock,
    format_stock_report,
    DEFAULT_COVERAGE_DAYS,
    DEFAULT_WINDOW_DAYS,
)

# Bot створюємо лише за наявності токена — щоб імпорт main.py не падав,
# поки STOCK_BOT_TOKEN ще не заведено (main.py стартує полінг під тим же if).
stock_bot = (
    Bot(
        token=settings.STOCK_BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    if settings.STOCK_BOT_TOKEN
    else None
)
stock_dp = Dispatcher()


@stock_dp.message(Command("start", "help"))
async def cmd_start(message: Message):
    private = message.chat.type == "private"
    await message.answer(
        "📦 <b>Бот закупівель</b>\n\n"
        "Рахую, скільки має бути на складі за темпом продажів із CRM.\n\n"
        "📋 Інвентаризація — порахувати залишки, бот сам запише в таблицю\n"
        "/stock — рекомендований залишок по ключових товарах\n"
        "/whoami — мій chat_id\n\n"
        f"<i>Логіка: середній продаж/день × {DEFAULT_COVERAGE_DAYS} дн покриття "
        f"(швидкість за {DEFAULT_WINDOW_DAYS} дн).</i>",
        reply_markup=STOCKTAKE_MENU if private else None,
    )


@stock_dp.message(Command("whoami"))
async def cmd_whoami(message: Message):
    await message.answer(
        f"chat_id: <code>{message.chat.id}</code>\n"
        f"type: {message.chat.type}"
    )


@stock_dp.message(Command("stock"))
async def cmd_stock(message: Message):
    await message.answer("⏳ Рахую залишок за продажами...")
    try:
        rows = await compute_recommended_stock()
    except Exception as e:
        await message.answer(f"❌ Помилка: {type(e).__name__}: {e}")
        return
    await message.answer(format_stock_report(rows), disable_web_page_preview=True)


# ---------- Автонадходження з групи «Розрахунки з постачальниками» (13.12.2026) ----------
# Бот у групі МОВЧИТЬ: читає посилання KeyCRM / bitrix і файли PDF/XLS, пише в «Закуп товару».
# Потрібно: бот доданий у групу + у BotFather /setprivacy → Disable. RECEIPTS_MODE=off — вимкнути.
import asyncio as _asyncio
import io as _io
import logging as _logging
import os as _os

import httpx as _httpx
from aiogram import F

_rlog = _logging.getLogger("receipts")
_seen_chats = set()
_rlock = _asyncio.Lock()  # по одному документу: інакше два рахунки підряд займуть той самий вільний рядок
try:
    from zoneinfo import ZoneInfo as _ZI
    _KYIV = _ZI("Europe/Kyiv")
except Exception:  # pragma: no cover
    _KYIV = None


def _receipts_chat(message: Message) -> bool:
    if _os.getenv("RECEIPTS_MODE", "on") == "off":
        return False
    want = _os.getenv("STOCK_RECEIPTS_CHAT_ID", "").strip()
    if want:
        return str(message.chat.id) == want
    return "розрахунки з постачальниками" in (message.chat.title or "").lower()


async def _ingest(data: bytes, filename: str, msg_dt: str, url: str = None):
    from src.purchasing.receipts import ingest
    try:
        async with _rlock:
            res = await _asyncio.to_thread(ingest, data, filename, msg_dt, url)
        print(f"[receipts] {filename}: {res}", flush=True)  # INFO у проєкті не виводиться
    except Exception as e:  # noqa — у групу нічого не пишемо
        _rlog.exception("receipts: failed %s: %s", filename, e)


@stock_dp.message(F.chat.type.in_({"group", "supergroup"}))
async def on_group_message(message: Message):
    ok = _receipts_chat(message)
    if message.chat.id not in _seen_chats:  # один раз після старту: видно, що бот чує групу
        _seen_chats.add(message.chat.id)
        print(f"[receipts] бачу групу {message.chat.id}, читаю рахунки: {'так' if ok else 'ні'}", flush=True)
    if not ok:
        return
    from src.purchasing.receipts import URL_RE
    msg_dt = message.date.astimezone(_KYIV).strftime("%Y-%m-%d %H:%M:%S")
    text = (message.text or message.caption or "")
    for u in URL_RE.findall(text):
        u = u.rstrip(").,")
        try:
            async with _httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
                r = await c.get(u)
            if r.status_code == 200:
                name = u.split("?")[0].rsplit("/", 1)[-1] or "doc.pdf"
                await _ingest(r.content, name, msg_dt, u)
            else:
                _rlog.warning("receipts: %s HTTP %s", u[:80], r.status_code)
        except Exception as e:  # noqa
            _rlog.warning("receipts: download failed %s: %s", u[:80], e)
    doc = message.document
    if doc and (doc.file_name or "").lower().endswith((".pdf", ".xls", ".xlsx")) and (doc.file_size or 0) < 20_000_000:
        buf = _io.BytesIO()
        await message.bot.download(doc, destination=buf)
        await _ingest(buf.getvalue(), doc.file_name, msg_dt)
    # скрін замовлення (фото або зображення файлом) — лише з підписом «Smart4derma» / «Hubislab»
    img = message.photo[-1] if message.photo else (doc if doc and (doc.mime_type or "").startswith("image/") else None)
    if img and (img.file_size or 0) < 5_000_000:
        from src.purchasing.order_shot import ingest_order, order_group
        group = order_group(text)
        if group:
            try:
                buf = _io.BytesIO()
                await message.bot.download(img, destination=buf)
                async with _rlock:
                    res = await _asyncio.to_thread(ingest_order, buf.getvalue(), message.message_id, msg_dt, group)
                print(f"[receipts] скрін {group} {message.message_id}: {res}", flush=True)
            except Exception as e:  # noqa — у групу нічого не пишемо
                _rlog.exception("receipts: failed screenshot %s: %s", message.message_id, e)


# останнім: команди /start, /whoami, /stock і група обробляються вище
stock_dp.include_router(stocktake_router)
