"""Розподіл чатів за графіком змін (погоджено з власником 29.12.2026).

- Канали з вхідним потоком: Instagram, Facebook, два Telegram-боти. Viber і Telegram «SKIN. ONE» —
  вихідні (менеджерки пишуть самі), їх не чіпаємо.
- Працює 07:00–23:00 Київ. Нічні чати (після 23:00) розподіляє о 07:00 на тих, хто на зміні сьогодні.
- Черга (уточнення власника 29.12): чат має бути в тієї на зміні, чия зараз черга, — у кого сьогодні менше нових
  чатів цього каналу (рівно — у кого менше разом; знову рівно — черга будь-чия, лишаємо як є). Якщо Sitniks віддав
  його тій, хто не на зміні, або на зміні, але поза чергою, — передаємо.
- Давні клієнтки (власник 29.12): чат створено раніше, клієнтка сьогодні написала. Її менеджерка на зміні — чат
  лишається в неї навіть поза чергою; вихідна — передаємо тій, чия черга, і там він і залишається (менеджерка, яка
  спілкувалась останньою). У чергу йде +1, лише якщо клієнтка повернулась після доби тиші (RETURN_H);
  продовження вчорашньої розмови в черзі не рахуємо. Раз на день на чат, за першим повідомленням.
- Не чіпаємо: чати, де жива менеджерка сьогодні вже відповіла (нові при цьому йдуть у чергу); чати, які хтось віддав не-менеджерці
  (власник, пакування…); чати, які вже розглянули раз (ручну передачу людиною бот не перебиває).
- Графік — Google-таблиця «Робочий графік» (schedule.py), змінюється без деплою; запасна копія — Supabase chat_shifts.
  Немає графіка на день — нічого не робимо й попереджаємо власника.

Режими (env CHAT_ASSIGN_MODE): off | shadow (за замовчуванням — лише журнал і звіт) | live.
"""
from __future__ import annotations

import asyncio
import os
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import Optional

import pytz

KYIV = pytz.timezone("Europe/Kiev")
HOURS = (time(7, 0), time(23, 0))
POLL_SEC = 20         # щоб передати раніше, ніж менеджерка поза чергою почне відповідати
RETURN_H = 24        # тиша в чаті, після якої давня клієнтка рахується в черзі
OLD_PER_TICK = 3     # давніх чатів за прохід (кожен — запит повідомлень; ліміт Sitniks спільний з агентами)
WINDOW_MIN = 20       # звичайний прохід; перший прохід дня або після рестарту — від 23:00 учора

# id — з GET /managers (assignedManagerId усередині чату — ІНШИЙ номер, PUT його відхиляє)
MANAGER_IDS = {"Діана": 16714, "Віка": 16753, "Даша": 22600, "Ліза": 16721}
ACCOUNTS = {"Діана Кириченко 2": "Діана", "Діана Кириченко": "Діана", "Вікторія Тумаш 2": "Віка",
            "Вікторія Тумаш": "Віка", "Даша": "Даша", "Єлизавета": "Ліза", "Елизавета": "Ліза"}
SOURCES = {"instagram": "Instagram", "facebook": "Facebook", "telegram_bot": "Telegram-бот"}


def mode() -> str:
    m = (os.getenv("CHAT_ASSIGN_MODE") or "shadow").strip().lower()
    return m if m in ("off", "shadow", "live") else "shadow"


def night_start(now: datetime) -> datetime:
    """23:00 попереднього дня — від цього моменту чати належать сьогоднішній зміні."""
    d = now.astimezone(KYIV).date() - timedelta(days=1)
    return KYIV.localize(datetime.combine(d, HOURS[1]))


def working(now: datetime) -> bool:
    return HOURS[0] <= now.astimezone(KYIV).time() < HOURS[1]


def decide(assigned: Optional[str], on_shift: list, counts: Counter, channel: str) -> tuple:
    """(дія, менеджерка): keep — лишаємо; move — передаємо; foreign — чужий акаунт, не чіпаємо.
    counts — Counter {(менеджерка, канал): нових чатів сьогодні}."""
    name = (assigned or "").strip()
    who = ACCOUNTS.get(name)
    if name and not who:
        return "foreign", None
    key = lambda m: (counts[(m, channel)], sum(n for (x, _), n in counts.items() if x == m))
    best = min(key(m) for m in on_shift)
    turn = [m for m in on_shift if key(m) == best]
    return ("keep", who) if who in turn else ("move", turn[0])


def old_state(msgs: list, user_id: str, start: datetime, full_page: bool) -> tuple:
    """(клієнтка писала з початку зміни, повернулась після доби тиші, менеджерка сьогодні вже відповіла)."""
    from src.price_agent.agent import _ts, is_human_mgr
    msgs = sorted(msgs, key=lambda m: m["createdAt"])
    today = [m for m in msgs if _ts(m["createdAt"]) >= start]
    first = next((m for m in today if m.get("sentBy") == user_id), None)
    if not first:
        return False, False, False
    prev = [m for m in msgs if m["createdAt"] < first["createdAt"]]
    # попередніх на сторінці немає, а вона повна — розмова жвава, це продовження
    back = (_ts(first["createdAt"]) - _ts(prev[-1]["createdAt"]) >= timedelta(hours=RETURN_H)) if prev else not full_page
    return True, back, any(is_human_mgr(m) for m in today)


# ---------- Supabase ----------

def _db():
    from src.database.supabase_client import get_client
    return get_client()


def _copy(day: date) -> list:
    r = _db().table("chat_shifts").select("managers").eq("day", day.isoformat()).execute().data or []
    names = r[0]["managers"] if r else []
    bad = [n for n in names if n not in MANAGER_IDS]
    if bad:
        raise ValueError(f"невідомі імена в графіку на {day}: {bad}")
    return names


def _save_copy(days: dict):
    """Лише відмінності; минулі дні не чіпаємо — за ними вже розподілено."""
    today = datetime.now(KYIV).date()
    days = {d.isoformat(): v for d, v in days.items() if d >= today}
    if not days:
        return
    t = _db().table("chat_shifts")
    old = {r["day"]: r["managers"] for r in t.select("day,managers").gte("day", min(days)).lte("day", max(days)).execute().data or []}
    new = [{"day": d, "managers": v} for d, v in days.items() if set(old.get(d) or []) != set(v)]
    if new:
        _db().table("chat_shifts").upsert(new, on_conflict="day").execute()
        print("[chat_assign] графік змінено в таблиці: " + "; ".join(f"{r['day']} {', '.join(r['managers'])}" for r in new), flush=True)


def load_shift(day: date) -> tuple:
    """(імена на зміні, попередження про таблицю | None)."""
    from src.assignment import schedule
    return schedule.shift(day, MANAGER_IDS, lambda: _copy(day), _save_copy)


def load_log(day: date, m: str) -> list:
    out, step = [], 1000
    while True:
        b = (_db().table("chat_assign_log").select("chat_id,channel,from_manager,to_manager,action,kind,counted")
             .eq("day", day.isoformat()).eq("mode", m).order("chat_id")
             .range(len(out), len(out) + step - 1).execute().data or [])
        out += b
        if len(b) < step:
            return out


def log_row(row: dict):
    _db().table("chat_assign_log").upsert(row, on_conflict="chat_id,mode,day").execute()


# ---------- Sitniks ----------

async def assign(sc, chat_id: str, manager: str):
    """Передати чат; кидає помилку, якщо Sitniks відмовив або відповідальна не змінилась."""
    for i in range(4):
        r = await sc.client.put(f"{sc.base_url}/chats/{chat_id}", headers=sc.headers,
                                json={"assignedManagerId": MANAGER_IDS[manager]})
        if r.status_code != 429:
            break
        await asyncio.sleep(2 ** (i + 1))
    if r.status_code >= 400:
        raise RuntimeError(f"Sitniks {r.status_code}: {r.text[:150]}")
    got = (await sc.get_chat(chat_id)).get("assignedManagerName")
    if ACCOUNTS.get(got) != manager:
        raise RuntimeError(f"після передачі відповідальна — {got}")


class Assigner:
    def __init__(self, m: str):
        self.mode = m
        self.day: Optional[date] = None
        self.done: set = set()
        self.counts: Counter = Counter()
        self.full_scan = True
        self.pending: dict = {}            # давні чати з новою активністю, ще не розглянуті
        self.seen: dict = {}               # chat_id → lastMessageCreatedAt, який уже перевірили
        self.old_since: Optional[datetime] = None
        self.fails: Counter = Counter()
        self.warned: set = set()

    async def warn(self, key, text: str):
        if key in self.warned:
            return
        self.warned.add(key)
        from src.price_agent.agent import notify_text
        await notify_text("⚠️ Розподіл чатів: " + text)

    def start_day(self, day: date):
        rows = load_log(day, self.mode)
        self.day, self.full_scan = day, True
        self.done = {r["chat_id"] for r in rows}
        self.counts = Counter((r["to_manager"], r["channel"]) for r in rows
                              if r["to_manager"] and r["counted"])
        self.fails.clear()
        self.pending, self.seen, self.old_since = {}, {}, None

    async def tick(self, sc, now: datetime):
        day = now.astimezone(KYIV).date()
        if day != self.day:
            self.start_day(day)
        on_shift, problem = await asyncio.to_thread(load_shift, day)
        if problem:
            await self.warn(("sheet", day, problem), f"таблиця «Робочий графік»: {problem}.\n"
                            f"Поки що працюю за попереднім графіком: {', '.join(on_shift) or 'його немає'}.")
        if not on_shift:
            await self.warn(("none", day), f"на {day:%d.%m} немає графіка змін — нові чати не розподіляю.")
            return
        start = night_start(now)
        if not self.full_scan:
            start = max(start, now - timedelta(minutes=WINDOW_MIN))
        chats = await sc.get_all_chats(start, now + timedelta(minutes=1), by_first_message=True)
        ok = True
        for c in sorted(chats, key=lambda x: x.get("createdAt") or ""):
            ch = SOURCES.get(c.get("initialSource"))
            if not ch or c["id"] in self.done:
                continue
            ok &= await self.guard(self.handle(sc, c, ch, on_shift, day), c["id"])
        self.full_scan = not ok     # невдалі чати могли вийти з 20-хв вікна — наступний прохід знову повний
        await self.tick_old(sc, now, on_shift, day)

    async def guard(self, coro, cid: str) -> bool:
        try:
            await coro
            return True
        except Exception as e:  # noqa: BLE001
            self.fails[cid] += 1
            print(f"[chat_assign] {cid} failed: {e}", flush=True)
            if self.fails[cid] >= 3:      # три спроби — далі не мучимо, кажемо власнику
                self.done.add(cid)
                from src.price_agent.agent import sitniks_link
                await self.warn(("chat", cid), f"чат не передано ({str(e)[:120]})\n🔗 {sitniks_link(cid)}")
            return False

    async def tick_old(self, sc, now: datetime, on_shift: list, day: date):
        """Давні клієнтки: новим чатам не заважає — не більше OLD_PER_TICK за прохід, решта чекає наступного."""
        night = night_start(now)
        since = max(night, self.old_since - timedelta(minutes=2)) if self.old_since else night
        chats = await sc.get_all_chats(since, now + timedelta(minutes=1))
        self.old_since = now
        for c in chats:
            if (c.get("initialSource") in SOURCES and c["id"] not in self.done
                    and datetime.fromisoformat(c["createdAt"].replace("Z", "+00:00")) < night
                    and self.seen.get(c["id"]) != c.get("lastMessageCreatedAt")):
                self.pending[c["id"]] = c
        for cid in sorted(self.pending, key=lambda x: self.pending[x].get("lastMessageCreatedAt") or "")[:OLD_PER_TICK]:
            c = self.pending[cid]
            if await self.guard(self.handle_old(sc, c, SOURCES[c["initialSource"]], on_shift, day, night), cid) or cid in self.done:
                self.pending.pop(cid, None)

    async def handle_old(self, sc, c: dict, channel: str, on_shift: list, day: date, night: datetime):
        d = await sc._get_with_retry(f"{sc.base_url}/chats/{c['id']}/messages", params={"limit": 50, "skip": 0})
        msgs = d.get("data") or []
        wrote, back, answered = old_state(msgs, c.get("userId"), night, len(msgs) >= 50)
        if not wrote:                     # писали лише ми — чекаємо на клієнтку
            self.seen[c["id"]] = c.get("lastMessageCreatedAt")
            return
        before = (c.get("assignedManagerName") or "").strip() or None
        if ACCOUNTS.get(before) not in on_shift:
            # перед передачею беремо свіжу відповідальну: чат міг почекати, а людина — вже передати його
            before = ((await sc.get_chat(c["id"])).get("assignedManagerName") or "").strip() or None
        who = ACCOUNTS.get(before)
        if who in on_shift:
            action = "keep"
        elif before and not who:
            action = "foreign"
        elif answered:
            action = "answered"
        else:
            action, who = "move", decide(None, on_shift, self.counts, channel)[1]
            if self.mode == "live":
                await assign(sc, c["id"], who)
        await self.record(c, channel, day, before, who, action, "old", bool(who) and back and who in on_shift)

    async def handle(self, sc, c: dict, channel: str, on_shift: list, day: date):
        before = (c.get("assignedManagerName") or "").strip() or None
        action, who = decide(before, on_shift, self.counts, channel)
        if action == "move":
            from src.price_agent.agent import is_human_mgr
            if any(is_human_mgr(m) for m in await sc.get_chat_messages(c["id"])):
                action, who = "answered", ACCOUNTS.get(before)
            elif self.mode == "live":
                await assign(sc, c["id"], who)
        await self.record(c, channel, day, before, who, action, "new", bool(who))

    async def record(self, c, channel, day, before, who, action, kind, counted):
        self.done.add(c["id"])
        if counted:
            self.counts[(who, channel)] += 1
        log_row({"chat_id": c["id"], "mode": self.mode, "day": day.isoformat(), "channel": channel,
                 "from_manager": before, "to_manager": who, "action": action, "kind": kind, "counted": counted,
                 "chat_created_at": c.get("createdAt")})
        if action == "move":
            print(f"[chat_assign] {self.mode} {kind} {c['id']} {channel}: {before or '—'} → {who}", flush=True)


async def run_loop():
    """Фонова задача в main.py."""
    m = mode()
    print(f"[chat_assign] mode={m}", flush=True)
    if m == "off":
        return
    from src.sitniks.client import SitniksClient
    sc, a, errors = SitniksClient(), Assigner(m), 0
    for d in (datetime.now(KYIV).date() + timedelta(days=n) for n in (0, 7)):
        try:
            on, problem = await asyncio.to_thread(load_shift, d)
            from src.assignment.schedule import _cache
            src = "таблиця" if _cache[(d.year, d.month)][1] else "копія"
            print(f"[chat_assign] графік {d:%d.%m} ({src}): {', '.join(on) or 'немає'}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[chat_assign] графік {d:%d.%m}: {type(e).__name__}: {e}", flush=True)
    try:
        while True:
            now = datetime.now(KYIV)
            if working(now):
                try:
                    await a.tick(sc, now)
                    errors = 0
                except Exception as e:  # noqa: BLE001
                    errors += 1
                    a.full_scan = True
                    print(f"[chat_assign] tick failed: {type(e).__name__}: {e}", flush=True)
                    if errors == 10:
                        await a.warn(("tick", now.date(), now.hour), f"кілька хвилин поспіль не працює — {type(e).__name__}: {str(e)[:150]}")
            await asyncio.sleep(POLL_SEC)
    finally:
        await sc.close()


# ---------- звіт дня ----------

def report_text(day: date, m: str, on_shift: list, rows: list, next_shift: list) -> str:
    head = "📨 Розподіл чатів" if m == "live" else "👻 Розподіл чатів (тест — нічого НЕ передано)"
    lines = [f"{head} · {day:%d.%m}", "На зміні: " + (", ".join(on_shift) or "графіка немає")]
    q = [r for r in rows if r["to_manager"] and r["counted"]]
    for who in sorted({r["to_manager"] for r in q}, key=lambda w: (w not in on_shift, w)):
        mine = [r for r in q if r["to_manager"] == who]
        by = Counter(r["channel"] for r in mine)
        new = sum(r["kind"] == "new" for r in mine)
        lines.append(f"• {who}: {len(mine)} — нових {new}, повернулись {len(mine) - new} "
                     f"({', '.join(f'{ch} {by[ch]}' for ch in SOURCES.values() if by[ch])})")
    verb = "Передано" if m == "live" else "Передав би"
    act = Counter((r["kind"], r["action"]) for r in rows)
    lines.append(f"{verb}: нових {act[('new', 'move')]}, давніх {act[('old', 'move')]}")
    talk = sum(r["kind"] == "old" and not r["counted"] for r in rows)
    if talk:
        lines.append(f"Продовження розмов (поза чергою): {talk}")
    ans, fr = (act[("new", a)] + act[("old", a)] for a in ("answered", "foreign"))
    if ans:
        lines.append(f"Не чіпав, бо менеджерка вже відповіла: {ans}")
    if fr:
        lines.append(f"Не чіпав, бо чат на іншому акаунті: {fr}")
    lines.append("Завтра: " + (", ".join(next_shift) if next_shift else "⚠️ графіка немає, чати не розподілятимуться"))
    return "\n".join(lines)


async def report_job():
    from src.price_agent.agent import notify_text
    try:
        day, m = datetime.now(KYIV).date(), mode()
        (now_on, _), (next_on, _) = load_shift(day), load_shift(day + timedelta(days=1))
        await notify_text(report_text(day, m, now_on, load_log(day, m), next_on))
    except Exception as e:  # noqa: BLE001
        print(f"[chat_assign] report failed: {e}", flush=True)
        await notify_text(f"⚠️ Розподіл чатів: звіт не вийшов — {type(e).__name__}")
