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
from src.purchasing import stocktake_extra as ex

BTN = "📋 Інвентаризація"
MENU = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN)]], resize_keyboard=True)
router = Router()
router.message.filter(F.chat.type == "private")

walks = {}                          # user_id → Walk
cards = {}                          # user_id → Message (поточна картка з кнопками)
tasks = defaultdict(list)           # user_id → фонові записи в таблицю
failed = defaultdict(list)          # user_id → назви, що не записались
preps = {}                          # user_id → Task: зібрані посилки й надходження на початок підрахунку
extras = {}                         # user_id → Extra (питання після останньої позиції)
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


class Extra:
    """Два питання наприкінці: зібрані посилки → товар, що приїхав. Без списків питання пропускаються."""

    def __init__(self, w, counted, collected, deliveries, broken):
        self.w, self.counted, self.collected, self.deliveries, self.broken = w, counted, collected, deliveries, broken
        self.stages = [s for s, x in (("box", collected), ("rcp", deliveries)) if x]

    @property
    def stage(self):
        return self.stages[0] if self.stages else None

    @property
    def rows(self):
        return self.collected if self.stage == "box" else self.deliveries


async def _prep(day):
    """Що зібрано й що приїхало — фіксуємо на початку підрахунку. Лише читання."""
    def sheet():
        s = _sheet()
        rows = st.read_sheet(s)[0]
        return rows, ex.load_receipts(s, {r["code"] for r in rows}, day)
    rows, deliveries = await asyncio.to_thread(sheet)
    return await ex.load_collected(rows, day, {r["code"] for r in rows}), deliveries


def _start_prep(uid, day):
    old = preps.pop(uid, None)
    if old:
        old.cancel()
    preps[uid] = asyncio.create_task(_prep(day))


def extra_card(e):
    names = {x["code"]: x for x in e.w.items}
    head = "🧪 Тренування · " if e.w.test else ""
    if e.stage == "box":
        text = (f"{head}📦 <b>Зібрані, ще не відправлені посилки</b>\n\nПозначені товари додам до залишку: на полиці їх "
                "немає, а спишуться вони, коли посилка поїде.\n\n<b>Зніміть позначку</b>, якщо товару в посилці ще немає "
                "або ви порахували його на полиці.")
        notes = {x["n"]: x["note"] for x in e.collected if x["note"]}
        if notes:
            text += "\n\nНе вистачає в посилках:\n" + "\n".join(f"• {n}: {escape(v)}" for n, v in notes.items())
        lab = [f"{x['n']} · {x['code']} · {x['qty']:g} {names[x['code']]['unit']} · {names[x['code']]['name']}" for x in e.collected]
    else:
        text = (f"{head}🚚 <b>Що з цього вже лежало на полиці, коли ви рахували?</b>\n\nПозначте поставки, які вже "
                "розклали й порахували.\n")
        for d in e.deliveries:
            text += (f"\n<b>{escape(d['title'])}</b> ({escape(d['supplier'])})\n"
                     + "\n".join(f"• {escape(i['name'][:60])} — {i['qty']:g} {i['unit']}" for i in d["items"]) + "\n")
        lab = [f"{d['title']} · {d['supplier']}" for d in e.deliveries]
    if len(text) > 3900:  # обрізаємо по рядках, щоб не зламати розмітку
        text = _chunks([text])[0] + "\n…"
    rows = [[(f"{'✅' if x['on'] else '⬜️'} {s}"[:60], f"inv:ex:{e.stage}:{n}")] for n, (x, s) in enumerate(zip(e.rows, lab))]
    return text, _kb(*rows, [("Готово →", f"inv:ex:{e.stage}:ok")])


async def show_extra(uid, msg):
    e = extras[uid]
    if not e.stage:
        return await finish_all(uid, msg)
    text, kb = extra_card(e)
    await msg.answer(text, reply_markup=kb)


async def on_extra(uid, q, stage, val):
    e = extras.get(uid)
    if not e or e.stage != stage:
        return await q.answer("Ця картка вже неактуальна.")
    if val != "ok":
        await q.answer()
        x = e.rows[int(val)]
        x["on"] = not x["on"]
        return await q.message.edit_reply_markup(reply_markup=extra_card(e)[1])
    await q.answer()
    n = sum(x["on"] for x in e.rows)
    e.stages.pop(0)
    await q.message.edit_text(f"✅ {'Зібрані посилки' if stage == 'box' else 'Уже приїхало'}: позначено {n}")
    await show_extra(uid, q.message)


async def done(uid, msg):
    """Останню позицію пораховано → питання про посилки й поставки."""
    w = walks.pop(uid)
    counted = {c for c, r in w.done.items() if r}
    collected, deliveries, broken = [], [], False
    prep = preps.pop(uid, None)
    if counted and prep:
        if not prep.done():
            await msg.answer("⏳ Перевіряю зібрані посилки…")
        try:
            collected, deliveries = await asyncio.wait_for(prep, 180)
        except Exception as e:  # noqa — без підказок інвентаризація все одно завершується
            print(f"[stocktake] зібрані/надходження: {type(e).__name__}: {str(e)[:200]}", flush=True)
            broken = True
    collected = [x for x in collected if x["code"] in counted]
    deliveries = [{**d, "items": i} for d in deliveries if (i := [x for x in d["items"] if x["code"] in counted])]
    extras[uid] = Extra(w, counted, collected, deliveries, broken)
    await show_extra(uid, msg)


async def finish_all(uid, msg):
    e = extras.pop(uid)
    w, counted = e.w, e.counted
    names = {x["code"]: x["name"] for x in w.items}
    units = {x["code"]: x["unit"] for x in w.items}
    skipped = [names.get(c, c) for c, r in w.done.items() if not r]
    tail = f"\nПропущено ({len(skipped)}):\n" + "\n".join("• " + escape(n[:80]) for n in skipped) if skipped else ""
    moves = ex.receipt_moves(e.deliveries, w.day, datetime.now(st.KYIV).date())
    if w.test:
        box = ex.added(e.collected)
        extra = "\n\n📦 Додалось би із зібраних посилок:\n" + "\n".join(
            f"• {escape(names[c][:70])} — {q:g} {units[c]}" for c, q in box.items()) if box else ""
        for p in _chunks([f"🧪 Тренування завершено: {len(counted)} позицій. У таблицю нічого не записано.{tail}{extra}"]):
            await msg.answer(p, reply_markup=MENU)
        return
    await msg.answer("⏳ Записую і рахую, що замовити…")
    await asyncio.gather(*tasks.pop(uid, []))
    bad = failed.pop(uid, [])
    who = msg.chat.full_name

    async def sheet(title, fn, default):
        for n in range(3):
            try:
                async with _write():
                    return await asyncio.to_thread(lambda: fn(_sheet()))
            except Exception as err:  # noqa
                print(f"[stocktake] {title}, спроба {n + 1}: {type(err).__name__}: {str(err)[:200]}", flush=True)
                await asyncio.sleep(3 * (n + 1))
        bad.append(title)
        return default
    box = await sheet("Зібрані посилки", lambda s: ex.apply_collected(s, w.session, e.collected, who, uid), {})
    lost = await sheet("Дати надходжень", lambda s: ex.apply_receipts(s, moves), [])
    try:
        async with _write():
            order, way = await asyncio.to_thread(lambda: st.finish(_sheet(), set(counted)))
    except Exception as err:  # noqa
        print(f"[stocktake] підсумок: {type(err).__name__}: {str(err)[:200]}", flush=True)
        order = way = None
    text = f"✅ <b>Інвентаризацію завершено</b>\nПораховано: {len(counted)} з {len(w.items)}. Дата залишку: {w.day:%d.%m.%Y}."
    if bad:
        text += "\n\n⚠️ <b>Не записалось</b> (натисніть «Інвентаризація» → «Продовжити»):\n" + "\n".join("• " + escape(n[:80]) for n in bad)
    if e.broken:
        text += "\n\n⚠️ Не вдалося перевірити зібрані посилки й поставки: залишок записано лише з полиці."
    if lost:
        text += "\n\n⚠️ Ці рядки в «Надходженнях» змінились, поки ви рахували, дату не виправлено: " + ", ".join(sorted(set(lost)))
    text += ("\n" + tail if tail else "")
    parts = [text]
    if box:
        parts.append("📦 <b>Додано із зібраних посилок</b> (на полиці + зібране)\n" + "\n".join(
            f"• {escape(names[c][:70])} — {b:g} + {a:g} {units[c]}" for c, (b, a) in sorted(box.items())))
    if order is None:
        parts.append("Список на замовлення порахується вночі о 04:40.")
    else:
        lines = [f"• {escape(n[:70])} — <b>{q}</b>" for _, n, q in order]
        parts.append(f"🛒 <b>Замовити ({len(order)})</b>\n" + ("\n".join(lines) if lines else "Нічого: усього вистачає."))
        if way:
            parts.append("🚚 <b>В дорозі (до залишку ще не додано)</b>\n" + "\n".join(f"• {escape(n[:70])} — {q}" for _, n, q in way))
    targets = {uid, owner()} - {0}
    for p in _chunks(parts):
        for t in targets:
            try:
                await msg.bot.send_message(t, p, reply_markup=MENU if t == uid else None)
            except Exception as err:  # noqa
                print(f"[stocktake] підсумок не надіслано: {type(err).__name__}", flush=True)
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
        if key == "ex":
            return await on_extra(uid, q, act, val)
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
    extras.pop(uid, None)
    _start_prep(uid, day)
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
    if uid in extras:
        return await message.answer("Позначте потрібне кнопками вище й натисніть «Готово →».")
    if uid not in walks:
        return await message.answer(f"Натисніть «{BTN}», щоб почати або продовжити.", reply_markup=MENU)
    async with locks[uid]:
        w = walks.get(uid)
        if not w or not w.item:
            return
        n = st.parse_number(message.text)
        await step(uid, message.from_user, message, "bad" if n is None else w.answer(n))
