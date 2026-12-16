"""Діалог «📋 Інвентаризація» у боті закупівель (приватні чати). Логіка й запис — src/purchasing/stocktake.py.

Доступ: власник (TELEGRAM_SHADOW_CHAT_ID) і ті, кого він дозволив кнопкою. Підключається в stock_bot.py.
"""
import asyncio
from collections import defaultdict
from datetime import datetime
from html import escape

from aiogram import F, Router
from aiogram.filters import Command, or_f
from aiogram.types import (CallbackQuery, InlineKeyboardButton as B, InlineKeyboardMarkup as KB, KeyboardButton,
                           Message, ReplyKeyboardMarkup)

from src.config import settings
from src.purchasing import stocktake as st

BTN = "📋 Інвентаризація"
MENU = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN)]], resize_keyboard=True)
router = Router()
router.message.filter(F.chat.type == "private")

walks = {}                          # user_id → Walk
cards = {}                          # user_id → Message (поточна картка з кнопками)
tasks = defaultdict(list)           # user_id → фонові записи в таблицю
failed = defaultdict(list)          # user_id → назви, що не записались
locks = defaultdict(asyncio.Lock)   # одна людина — один крок за раз
_wlock = None                       # у таблицю — по одному
_allowed = None


def _sheet():
    from src.purchasing.receipts import _svc
    return _svc()


def _write():
    global _wlock
    if _wlock is None:  # створюємо вже в робочому циклі подій
        _wlock = asyncio.Lock()
    return _wlock


def owner():
    return settings.TELEGRAM_SHADOW_CHAT_ID


async def _log():
    def f():
        s = _sheet()
        st.ensure_log(s)
        return st.read_log(s)
    return await asyncio.to_thread(f)


async def has_access(uid):
    global _allowed
    if uid == owner():
        return True
    if _allowed is None:
        _allowed = st.allowed_ids(await _log())
    return uid in _allowed


def _kb(*rows):
    return KB(inline_keyboard=[[B(text=t, callback_data=d) for t, d in row] for row in rows if row])


def card(w):
    """Текст і кнопки поточного кроку."""
    it, k = w.item, w.key
    cb = lambda a, v="": f"inv:{k}:{a}:{v}"  # noqa: E731
    head = (f"{'🧪 Тренування · ' if w.test else ''}<b>{w.i + 1} з {len(w.items)}</b> · "
            f"{'💧 РОЗПИВ' if it['decant'] else '📦 ПАКУВАННЯ'}\n<b>{escape(it['name'])}</b>\n<i>{it['code']}</i>\n\n")
    nav = [("← Назад", cb("back"))] if w.i or w.step != "whole" else []
    nav += [("Пропустити", cb("skip"))]
    if w.step == "confirm":
        return (head + f"⚠️ Вийшло <b>{escape(st.lots_text(w.pending))}</b> — це незвично багато. Усе правильно?",
                _kb([("Так, правильно", cb("yes")), ("Виправити", cb("back"))]))
    if w.step == "vol":
        return (head + "Який обʼєм цих банок? Виберіть або впишіть у мл.\n<i>Лише банки, з яких робите розпив.</i>",
                _kb([(f"{v} мл", cb("vol", v)) for v in it["vols"]], [("← Назад", cb("back"))]))
    if w.step == "whole":
        q = f"Скільки <b>цілих</b> банок по <b>{w.vol} мл</b>?" if it["decant"] else "Скільки <b>штук</b> на полиці?"
        if it["own_row"] and (w.vol in it["own_row"] or w.vol == it["vol"]):
            own = " і ".join(f"{v} мл" for v in it["own_row"])
            q += (f"\n<i>Банки {own} для продажу цілими будуть окремою позицією. Тут — лише ті, що підуть на розпив: "
                  "кожну банку рахуємо один раз.</i>")
        if not it["decant"] and it["code"] in w.own_packs:
            q += "\n<i>Лише цілі для продажу, без тих, що вже порахували в розпиві.</i>"
        q += "\nНатисніть кнопку або просто напишіть число, наприклад 30."
        first = 5 if it["decant"] else 10  # спершу 0–4 / 0–9, далі по 10 на кожне «Більша кількість»
        lo, hi = (0, first) if not w.page else (first + 10 * (w.page - 1), first + 10 * w.page)
        rows = [[(str(n), cb("n", n)) for n in range(a, a + 5)] for a in range(lo, hi, 5)]
        rows.append(([("← Менша", cb("less"))] if w.page else []) + [("Більша кількість →", cb("more"))])
        if it["decant"]:
            other = [(f"Банки {v} мл", cb("vol", v)) for v in it["vols"] if v != w.vol and v not in [b for _, b in w.lots]]
            rows += [other, [("Інший обʼєм", cb("othervol"))]]
        return head + q, _kb(*rows, nav)
    got = "".join(f"Цілих: {a} × {b} мл\n" for a, b in w.lots)
    q = got + f"Скільки у <b>відкритій</b> банці на <b>{w.vol} мл</b>? Натисніть частку або впишіть мл.\n<i>Відкритих кілька — впишіть мл разом.</i>"
    if it["only_shared"]:
        q += f"\n<i>Цілі по {w.vol} мл не рахуйте — вони будуть наступною позицією.</i>"
    fr = [(f"{t} · {round(w.vol * f)} мл", cb("n", round(w.vol * f))) for t, f in st.FRACTIONS]
    left = [v for v in it["vols"] if v not in [b for _, b in w.lots]]
    more = [] if it["only_shared"] else [(f"+ Банки {v} мл", cb("vol", v)) for v in left] or [("+ Інший обʼєм", cb("othervol"))]
    return head + q, _kb([("Відкритої немає", cb("n", 0))], fr[:2], fr[2:], more, nav)


async def show(uid, msg):
    w = walks[uid]
    if not w.item:
        return await done(uid, msg)
    text, kb = card(w)
    cards[uid] = await msg.answer(text, reply_markup=kb)


async def close_card(uid, text=None):
    """Стара картка стає коротким рядком без кнопок."""
    c = cards.pop(uid, None)
    if c:
        try:
            await (c.edit_text(text) if text else c.delete())
        except Exception:  # noqa — картку могли видалити
            pass


def _bg(uid, title, fn, /, *a, **k):
    """Запис у фоні з повторами: наступна позиція з'являється без очікування таблиці."""
    async def run():
        for n in range(4):
            try:
                async with _write():
                    await asyncio.to_thread(lambda: fn(_sheet(), *a, **k))
                return
            except Exception as e:  # noqa
                print(f"[stocktake] запис «{title}» спроба {n + 1}: {type(e).__name__}: {str(e)[:150]}", flush=True)
                await asyncio.sleep(3 * (n + 1))
        failed[uid].append(title)
    tasks[uid].append(asyncio.create_task(run()))


def _store(uid, user, w, rec):
    if not w.test:
        _bg(uid, rec["item"]["name"], st.save, rec, w.session, w.day, user.full_name, uid)


async def step(uid, user, msg, res):
    """Після відповіді: записати, закрити картку, показати далі."""
    w = walks[uid]
    if res == "bad":
        return await msg.answer("Не зрозумів число. Впишіть, наприклад, <code>3</code>.")
    if isinstance(res, dict):
        _store(uid, user, w, res)
        await close_card(uid, f"✅ {escape(res['item']['name'])} — <b>{escape(st.lots_text(res))}</b>")
    else:
        await close_card(uid)
    await show(uid, msg)


async def done(uid, msg):
    w = walks.pop(uid)
    counted = [c for c, r in w.done.items() if r]
    names = {x["code"]: x["name"] for x in w.items}
    skipped = [names.get(c, c) for c, r in w.done.items() if not r]
    tail = f"\nПропущено ({len(skipped)}):\n" + "\n".join("• " + escape(n[:80]) for n in skipped) if skipped else ""
    if w.test:
        return await msg.answer(f"🧪 Тренування завершено: {len(counted)} позицій. У таблицю нічого не записано.{tail}",
                                reply_markup=MENU)
    await msg.answer("⏳ Записую і рахую, що замовити…")
    await asyncio.gather(*tasks.pop(uid, []))
    bad = failed.pop(uid, [])
    try:
        async with _write():
            order, way = await asyncio.to_thread(lambda: st.finish(_sheet(), set(counted)))
    except Exception as e:  # noqa
        print(f"[stocktake] підсумок: {type(e).__name__}: {str(e)[:200]}", flush=True)
        order = way = None
    text = f"✅ <b>Інвентаризацію завершено</b>\nПораховано: {len(counted)} з {len(w.items)}. Дата залишку: {w.day:%d.%m.%Y}."
    if bad:
        text += "\n\n⚠️ <b>Не записалось</b> (натисніть «Інвентаризація» → «Продовжити»):\n" + "\n".join("• " + escape(n[:80]) for n in bad)
    text += ("\n" + tail if tail else "")
    parts = [text]
    if order is None:
        parts.append("Список на замовлення порахується вночі о 04:40.")
    else:
        lines = [f"• {escape(n[:70])} — <b>{q}</b>" for _, n, q in order]
        parts.append(f"🛒 <b>Замовити ({len(order)})</b>\n" + ("\n".join(lines) if lines else "Нічого: усього вистачає."))
        if way:
            parts.append("🚚 <b>В дорозі (до залишку ще не додано)</b>\n" + "\n".join(f"• {escape(n[:70])} — {q}" for _, n, q in way)
                         + "\n<i>Якщо щось із цього вже лежало на полиці й пораховане — поставте в «Надходженнях» кількість 0.</i>")
    targets = {uid, owner()} - {0}
    for p in _chunks(parts):
        for t in targets:
            try:
                await msg.bot.send_message(t, p, reply_markup=MENU if t == uid else None)
            except Exception as e:  # noqa
                print(f"[stocktake] підсумок не надіслано: {type(e).__name__}", flush=True)
    if not bad:
        _bg(uid, "кінець", st.log_row, w.session, "кінець", "", uid)


def _chunks(parts, limit=3800):
    out = []
    for p in parts:
        cur = ""
        for line in p.split("\n"):
            if len(cur) + len(line) > limit:
                out.append(cur)
                cur = ""
            cur += line + "\n"
        out.append(cur.strip())
    return [x for x in out if x]


SHIP_Q = ("Сьогоднішні посилки вже відправлені?\n\n<i>Якщо частину вже зібрали, а частину ні — спершу закінчіть відправку, "
          "потім рахуйте: інакше залишок не зійдеться.</i>")


def _ship_kb(mode):
    return _kb([("Так, усі відправлені", f"inv:go:{mode}:1")], [("Ні, ще жодної не збирали", f"inv:go:{mode}:0")])


@router.message(or_f(F.text == BTN, Command("inventory")))
async def start(message: Message):
    uid = message.from_user.id
    if not await has_access(uid):
        await message.answer("Запит на доступ надіслано Дмитру. Щойно він дозволить — натисніть кнопку ще раз.")
        await message.bot.send_message(
            owner(), f"🔑 <b>{escape(message.from_user.full_name)}</b> просить доступ до інвентаризації. Дозволити?",
            reply_markup=_kb([("Дозволити", f"inv:acc:{uid}:1"), ("Ні", f"inv:acc:{uid}:0")]))
        return
    u = await _unfinished(uid)
    rows = [[("Почати", "inv:ask:new:")]]
    text = ("📋 <b>Інвентаризація</b>\nПоказую позиції по одній, ви вводите кількість — вона одразу йде в таблицю. "
            "Перервались — натисніть «Інвентаризація» ще раз і продовжите з того ж місця.")
    if u:
        rows = [[(f"Продовжити (зроблено {len(u[1])})", "inv:ask:resume:")], [("Почати спочатку", "inv:ask:new:")]]
        text = "Є незавершена інвентаризація. Продовжити?"
    await message.answer(text, reply_markup=_kb(*rows, [("🧪 Потренуватись без запису", "inv:go:test:1")]))


async def _unfinished(uid):
    await asyncio.gather(*[t for t in tasks.get(uid, []) if not t.done()])
    return st.unfinished(await _log(), uid)


@router.callback_query(F.data.startswith("inv:"))
async def on_button(q: CallbackQuery):
    global _allowed
    uid, (_, key, act, val) = q.from_user.id, q.data.split(":", 3)
    if key == "acc":
        await q.answer()
        if uid != owner():
            return
        who = int(act)
        ok = val == "1"
        await asyncio.to_thread(lambda: st.log_row(_sheet(), "", "доступ" if ok else "без доступу", "дозвіл власника", who))
        _allowed = None
        await q.message.edit_text(("✅ Доступ надано: " if ok else "🚫 Доступ не надано: ") + str(who))
        if ok:
            await q.bot.send_message(who, f"✅ Доступ є. Натисніть «{BTN}».", reply_markup=MENU)
        return
    if not await has_access(uid):
        return await q.answer("Немає доступу")
    async with locks[uid]:
        if key == "ask":
            await q.answer()
            return await q.message.edit_text(SHIP_Q, reply_markup=_ship_kb(act))
        if key == "go":
            await q.answer()
            return await begin(uid, q, act, val == "1")
        w = walks.get(uid)
        if not w or not w.item or key != w.key:
            return await q.answer("Ця картка вже неактуальна. Натисніть «Інвентаризація» → «Продовжити»." if not w else "")
        await q.answer()
        if act in ("more", "less"):  # та сама картка, інші числа
            w.page = max(0, w.page + (1 if act == "more" else -1))
            return await q.message.edit_reply_markup(reply_markup=card(w)[1])
        if act == "back":
            w.back()
            res = "ask"
        elif act == "skip":
            it = w.item
            w.skip()
            if not w.test:
                _bg(uid, it["name"], st.log_row, w.session, "пропущено", q.from_user.full_name, uid, code=it["code"], name=it["name"])
            await close_card(uid, f"⏭ {escape(it['name'])} — пропущено")
            return await show(uid, q.message)
        elif act == "othervol":
            w.step, res = "vol", "ask"
        elif act == "vol":
            w.choose_vol(val)
            res = "ask"
        elif act == "yes":
            res = w.accept()
        else:
            res = w.answer(float(val))
        await step(uid, q.from_user, q.message, res)


async def begin(uid, q, mode, shipped):
    day = st.stock_day(shipped)
    items = await asyncio.to_thread(lambda: st.load_items(_sheet()))
    u = await _unfinished(uid) if mode == "resume" else None
    session = u[0] if u else datetime.now(st.KYIV).strftime("%Y-%m-%d %H:%M:%S")
    walks[uid] = st.Walk(items, session, day, test=mode == "test", done=u[1] if u else {})
    await close_card(uid)
    if mode == "test":
        await q.message.edit_text("🧪 Тренування: у таблицю нічого не пишеться.")
    else:
        await q.message.edit_text(f"Поїхали! Дата залишку: <b>{day:%d.%m.%Y}</b>."
                                  + ("" if shipped else "\nДорахуйте до початку сьогоднішньої відправки."))
        if not u:
            _bg(uid, "старт", st.log_row, session, "старт", q.from_user.full_name, uid, day=day.strftime("%d.%m.%Y"))
    await show(uid, q.message)


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message):
    uid = message.from_user.id
    if uid not in walks:
        return await message.answer(f"Натисніть «{BTN}», щоб почати або продовжити.", reply_markup=MENU)
    async with locks[uid]:
        w = walks.get(uid)
        if not w or not w.item:
            return
        n = st.parse_number(message.text)
        await step(uid, message.from_user, message, "bad" if n is None else w.answer(n))
