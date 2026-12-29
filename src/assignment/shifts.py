"""Розподіл НОВИХ чатів за графіком змін (погоджено з власником 29.12.2026).

- Канали з вхідним потоком: Instagram, Facebook, два Telegram-боти. Viber і Telegram «SKIN. ONE» —
  вихідні (менеджерки пишуть самі), їх не чіпаємо.
- Працює 07:00–23:00 Київ. Нічні чати (після 23:00) розподіляє о 07:00 на тих, хто на зміні сьогодні.
- Черга (уточнення власника 29.12): чат має бути в тієї на зміні, чия зараз черга, — у кого сьогодні менше нових
  чатів цього каналу (рівно — у кого менше разом; знову рівно — черга будь-чия, лишаємо як є). Якщо Sitniks віддав
  його тій, хто не на зміні, або на зміні, але поза чергою, — передаємо.
- Не чіпаємо: старі чати; чати, де жива менеджерка вже відповіла (але вони йдуть у чергу); чати, які хтось віддав не-менеджерці
  (власник, пакування…); чати, які вже розглянули раз (ручну передачу людиною бот не перебиває).
- Графік — таблиця Supabase chat_shifts (день → імена), змінюється без деплою. Немає графіка на день — нічого
  не робимо й попереджаємо власника.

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


# ---------- Supabase ----------

def _db():
    from src.database.supabase_client import get_client
    return get_client()


def load_shift(day: date) -> list:
    r = _db().table("chat_shifts").select("managers").eq("day", day.isoformat()).execute().data or []
    names = r[0]["managers"] if r else []
    bad = [n for n in names if n not in MANAGER_IDS]
    if bad:
        raise ValueError(f"невідомі імена в графіку на {day}: {bad}")
    return names


def load_log(day: date, m: str) -> list:
    out, step = [], 1000
    while True:
        b = (_db().table("chat_assign_log").select("chat_id,channel,from_manager,to_manager,action")
             .eq("day", day.isoformat()).eq("mode", m).order("chat_id")
             .range(len(out), len(out) + step - 1).execute().data or [])
        out += b
        if len(b) < step:
            return out


def log_row(row: dict):
    _db().table("chat_assign_log").upsert(row, on_conflict="chat_id,mode").execute()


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
        self.counts = Counter((r["to_manager"], r["channel"]) for r in rows if r["to_manager"])
        self.fails.clear()

    async def tick(self, sc, now: datetime):
        day = now.astimezone(KYIV).date()
        if day != self.day:
            self.start_day(day)
        on_shift = load_shift(day)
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
            try:
                await self.handle(sc, c, ch, on_shift, day)
            except Exception as e:  # noqa: BLE001
                ok = False
                self.fails[c["id"]] += 1
                print(f"[chat_assign] {c['id']} failed: {e}", flush=True)
                if self.fails[c["id"]] >= 3:      # три спроби — далі не мучимо, кажемо власнику
                    self.done.add(c["id"])
                    from src.price_agent.agent import sitniks_link
                    await self.warn(("chat", c["id"]), f"чат не передано ({str(e)[:120]})\n🔗 {sitniks_link(c['id'])}")
        self.full_scan = not ok     # невдалі чати могли вийти з 20-хв вікна — наступний прохід знову повний

    async def handle(self, sc, c: dict, channel: str, on_shift: list, day: date):
        before = (c.get("assignedManagerName") or "").strip() or None
        action, who = decide(before, on_shift, self.counts, channel)
        if action == "move":
            from src.price_agent.agent import is_human_mgr
            if any(is_human_mgr(m) for m in await sc.get_chat_messages(c["id"])):
                action, who = "answered", ACCOUNTS.get(before)
            elif self.mode == "live":
                await assign(sc, c["id"], who)
        self.done.add(c["id"])
        if who:
            self.counts[(who, channel)] += 1
        log_row({"chat_id": c["id"], "mode": self.mode, "day": day.isoformat(), "channel": channel,
                 "from_manager": before, "to_manager": who, "action": action,
                 "chat_created_at": c.get("createdAt")})
        if action == "move":
            print(f"[chat_assign] {self.mode} {c['id']} {channel}: {before or '—'} → {who}", flush=True)


async def run_loop():
    """Фонова задача в main.py."""
    m = mode()
    print(f"[chat_assign] mode={m}", flush=True)
    if m == "off":
        return
    from src.sitniks.client import SitniksClient
    sc, a, errors = SitniksClient(), Assigner(m), 0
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
    head = "📨 Розподіл нових чатів" if m == "live" else "👻 Розподіл нових чатів (тест — нічого НЕ передано)"
    lines = [f"{head} · {day:%d.%m}", "На зміні: " + (", ".join(on_shift) or "графіка немає")]
    by = Counter((r["to_manager"], r["channel"]) for r in rows if r["to_manager"])
    for who in sorted({w for w, _ in by}, key=lambda w: (w not in on_shift, w)):
        parts = [f"{ch} {by[(who, ch)]}" for ch in SOURCES.values() if by[(who, ch)]]
        lines.append(f"• {who}: {sum(n for (w, _), n in by.items() if w == who)} ({', '.join(parts)})")
    act = Counter(r["action"] for r in rows)
    lines.append(f"{'Передано' if m == 'live' else 'Передав би'}: {act['move']} · без змін: {act['keep']}")
    if act["answered"]:
        lines.append(f"Не чіпав, бо менеджерка вже відповіла: {act['answered']}")
    if act["foreign"]:
        lines.append(f"Не чіпав, бо чат на іншому акаунті: {act['foreign']}")
    lines.append("Завтра: " + (", ".join(next_shift) if next_shift else "⚠️ графіка немає, чати не розподілятимуться"))
    return "\n".join(lines)


async def report_job():
    from src.price_agent.agent import notify_text
    try:
        day, m = datetime.now(KYIV).date(), mode()
        await notify_text(report_text(day, m, load_shift(day), load_log(day, m), load_shift(day + timedelta(days=1))))
    except Exception as e:  # noqa: BLE001
        print(f"[chat_assign] report failed: {e}", flush=True)
        await notify_text(f"⚠️ Розподіл чатів: звіт не вийшов — {type(e).__name__}")
