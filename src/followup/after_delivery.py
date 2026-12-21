"""«Як вам догляд?» — повідомлення клієнтці після отримання посилки (A/B).

Погоджено з власником 03.12.2026:
- тригер — Нова Пошта «Відправлення отримано» (StatusCode 9/10/11), дата з RecipientDateTime;
- лише замовлення з чатом (chatId); текст — шаблон менеджерів «Як вам догляд?» без змін;
- надсилаємо НАСТУПНОГО дня після отримання о 11:00–13:00 Київ;
  виняток: якщо до ранку вікно Instagram/FB (~6 діб від останнього повідомлення клієнтки)
  закриється — пишемо в день отримання о 19:00–19:30;
- не пишемо, якщо після отримання в чаті вже була переписка, замовлення відмінене/повернене,
  або цю клієнтку вже питали за останні 90 днів — бот чи менеджерка вручну
  (власник 21.12.2026: 3 місяці замість 30 днів, щоб не питати постійних щоразу);
- повторні клієнтки (07.12.2026): пишемо лише якщо в замовленні є засіб, якого вона раніше
  не замовляла (питаємо саме про нові), або попереднє замовлення було понад 180 днів тому;
- контрольна група 20% (env AFTER_DELIVERY_CONTROL_PCT) — їм не пишемо; 2 місяці, далі всім;
- якщо клієнтка відповіла і менеджерка ще не відповіла — статус чату «В роботі» + копія в «Чернетки».

Режими (env AFTER_DELIVERY_MODE): off | shadow (за замовчуванням) | live.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
from datetime import datetime, time, timedelta
from typing import Optional

import pytz
from dateutil.parser import isoparse

KYIV = pytz.timezone("Europe/Kiev")

TEXT = ("Доброго дня.😊 Скажіть будь ласка, як вам домашній догляд? Цікавить, чи всі засоби "
        "комфортні по текстурі і у використанні, чи все підійшло? 😊")
# 1–2 засоби — як у ручних повідомленнях менеджерок («як вам маска? … чи комфортна …»)
TEXT_ONE = "{hello}! {e1}\nСкажіть, будь ласка, як вам {noun}? Цікавить, чи {adj} по текстурі і у використанні, чи все підійшло? {e2}"
TEXT_TWO = "{hello}! {e1}\nСкажіть, будь ласка, як вам {nouns}? Цікавить, чи комфортні по текстурі і у використанні, чи все підійшло? {e2}"
# повторне питання тій самій клієнтці — інший текст, щоб не виглядало шаблонно (затвердив власник 07.12.2026)
TEXT_AGAIN = [  # по черзі: 2-й раз — перший варіант, 3-й — другий, … (власник затвердив 07.12.2026)
    "{hello}! 🌸\nЯк вам {noun}? Чи все сподобалось — текстура, відчуття на шкірі? 😊",
    "{hello}! 🤍\nПідкажіть, як вам {noun}? Чи комфортно користуватись — текстура, відчуття на шкірі? 🌷",
    "{hello}! ✨\nЯк вам {noun}? Чи {nice} у використанні, чи все подобається? 💛",
]
NICE = {"m": "приємний", "f": "приємна", "n": "приємне", "p": "приємні"}
TEXT_MANY = "{hello}! {e1}\nСкажіть, будь ласка, як вам домашній догляд? Цікавить, чи всі засоби комфортні по текстурі і у використанні, чи все підійшло? {e2}"
# смайлики першого повідомлення (власник 07.12.2026): Б — 🤍…🙂, В — ☀️/🌙…😊; вибір стабільний для чату
EMOJI_SETS = {"Б": {"morning": ("🤍", "🙂"), "evening": ("🤍", "🙂")},
              "В": {"morning": ("☀️", "😊"), "evening": ("🌙", "😊")}}


def emoji_set(chat_id: Optional[str]) -> str:
    return "Б" if int(hashlib.sha1(("em:" + (chat_id or "")).encode()).hexdigest(), 16) % 2 == 0 else "В"
ADJ = {"m": "комфортний", "f": "комфортна", "n": "комфортне", "p": "комфортні"}
# (regex, назва, рід) — порядок важливий: специфічніше вище
KINDS = [
    (r"набір|set\b|kit\b", "набір", "m"),
    (r"патч|patch", "патчі", "p"),
    (r"кушон|cushion", "кушон", "m"),
    (r"сонцезах|spf|sunscreen", "сонцезахисний крем", "m"),
    (r"маск|mask", "маска", "f"),
    (r"сироват|serum|ампул|ampoule|бустер|booster|концентрат|concentrate|еліксир|elixir", "сироватка", "f"),
    (r"есенц|essence", "есенція", "f"),
    (r"тонер|toner|тонік|tonic|лосьйон|lotion", "тонер", "m"),
    (r"демакіяж|зняття макіяж|micellar|міцеляр", "засіб для демакіяжу", "m"),
    (r"пінк|foam|для вмив|cleans|очищ|вмиван|молочко|milk|soap|мило", "засіб для вмивання", "m"),
    (r"пілінг|peel|скраб|scrub|ексфол|exfol|ензим|enzyme|пудр", "пілінг", "m"),
    (r"олі[яї]|\boil\b", "олія", "f"),
    (r"бальзам|balm", "бальзам", "m"),
    (r"флюїд|fluid|емульс|emulsion", "флюїд", "m"),
    (r"шампун|shampoo", "шампунь", "m"),
    (r"кондиціон|conditioner", "кондиціонер", "m"),
    (r"спрей|spray|\bmist\b|міст\b", "спрей", "m"),
    (r"(крем|cream).{0,25}(очей|очі|eye)|eye\s*cream", "крем для очей", "m"),
    (r"гель|gel\b", "гель", "m"),
    (r"крем|cream|creme", "крем", "m"),
]


def kind_of(title: str) -> Optional[tuple]:
    t = (title or "").lower()
    for rx, noun, g in KINDS:
        if re.search(rx, t):
            return noun, g
    return None


def order_items(o: dict) -> list:
    """Платні позиції замовлення (подарунки з ціною 0 не рахуємо)."""
    items = o.get("offers") or o.get("products") or []
    return [p for p in items if (p.get("offerPriceDiscount") if p.get("offerPriceDiscount") is not None else p.get("price") or 0) > 0]


def product_key(p: dict) -> str:
    """Засіб без урахування об'єму: SKU без останнього сегмента (U-23-50 → U-23), інакше назва."""
    sku = (p.get("sku") or (p.get("productVariation") or {}).get("sku") or "").strip().upper()
    if sku:
        return "sku:" + (re.sub(r"-[^-]+$", "", sku) if sku.count("-") >= 2 else sku)
    t = (p.get("title") or "").lower()
    t = re.sub(r"^о-п\s+", "", t)
    t = re.sub(r"\d+[.,]?\d*\s*(мл|ml|г|g|шт)\b", "", t)
    return "t:" + re.sub(r"[^a-zа-яіїєґ]+", " ", t).strip()


def item_keys(p: dict) -> set:
    """Обидва ключі — щоб розпив з іншим SKU/назвою теж впізнався."""
    ks = {product_key(p)}
    t = dict(p); t.pop("sku", None); t["productVariation"] = {}
    tk = product_key(t)
    ks.add(tk)
    words = [w for w in tk[2:].split() if w not in ("об", "єм", "бренд", "sku")]
    if len(words) >= 5:   # розпив «О-П …» і повний об'єм часто різняться хвостом назви
        ks.add("w5:" + " ".join(words[:5]))
    return ks


def _named(p: dict) -> tuple:
    from src.followup.short_names import gender_of, name_by_sku, short_name
    k = kind_of(p.get("title"))
    n = name_by_sku(p.get("sku") or (p.get("productVariation") or {}).get("sku")) \
        or short_name(p.get("title") or "", None, k[0] if k else None)
    return n, gender_of(n)


def build_text(o: dict, slot: str, items: Optional[list] = None, named: bool = False, again: int = 0,
               emoji: str = "В") -> str:
    """again — скільки разів цій клієнтці вже питали (0 — вперше): обирає варіант TEXT_AGAIN по черзі."""
    """named=True (повторна клієнтка) — називаємо конкретний засіб («як вам крем Bio Renaturation Repair?»),
    бо вдома в неї вже можуть бути інші наші креми (власник 07.12.2026). Два засоби одного типу — теж з назвами."""
    hello = "Доброго вечора" if slot == "evening" else "Доброго дня"
    items = order_items(o) if items is None else items
    if again:
        if len(items) == 1:
            noun, g = _named(items[0])
        elif len(items) == 2:
            noun, g = " і ".join(_named(p)[0] for p in items), "p"
        else:
            noun, g = "домашній догляд", "m"
        return TEXT_AGAIN[(again - 1) % len(TEXT_AGAIN)].format(hello=hello, noun=noun, nice=NICE[g])
    e1, e2 = EMOJI_SETS.get(emoji, EMOJI_SETS["В"])["evening" if slot == "evening" else "morning"]
    if len(items) == 1:
        if named:
            noun, g = _named(items[0])
        else:
            k = kind_of(items[0].get("title"))
            noun, g = k if k else ("засіб", "m")
        return TEXT_ONE.format(hello=hello, noun=noun, adj=ADJ[g], e1=e1, e2=e2)
    if len(items) == 2:
        ks = [kind_of(p.get("title")) for p in items]
        if named or (all(ks) and ks[0][0] == ks[1][0]):
            nouns = " і ".join(_named(p)[0] for p in items)
        elif all(ks):
            nouns = f"{ks[0][0]} і {ks[1][0]}"
        else:
            nouns = "засоби"
        return TEXT_TWO.format(hello=hello, nouns=nouns, e1=e1, e2=e2)
    return TEXT_MANY.format(hello=hello, e1=e1, e2=e2)

RECEIVED_CODES = {"9", "10", "11"}
CANCEL_WORDS = ("відмін", "повер", "скасов", "отказ")
MORNING = (time(11, 0), time(13, 0))
EVENING = (time(19, 0), time(19, 30))
WINDOW_H = 6 * 24          # вікно Instagram/FB від останнього повідомлення клієнтки
SAFETY_MIN = 60            # запас до закриття вікна
REPEAT_DAYS = 90           # пауза між питаннями одній клієнтці (власник 21.12.2026: 3 місяці)
OLD_CLIENT_DAYS = 180      # попереднє замовлення давніше — питаємо як у нової
LOOKBACK_DAYS = 25         # замовлення, створені за стільки днів
REPLY_STATUS = "В роботі"
MAX_SENDS_PER_RUN = 60


def mode() -> str:
    m = (os.getenv("AFTER_DELIVERY_MODE") or "shadow").strip().lower()
    return m if m in ("off", "shadow", "live") else "shadow"


def control_pct() -> int:
    try:
        return max(0, min(100, int(os.getenv("AFTER_DELIVERY_CONTROL_PCT", "20"))))
    except ValueError:
        return 20


def group_of(chat_id: str) -> str:
    """Стабільний поділ: B — контроль (control_pct %), A — пишемо."""
    return "B" if int(hashlib.sha1(("ad:" + chat_id).encode()).hexdigest(), 16) % 100 < control_pct() else "A"


def _ts(s) -> Optional[datetime]:
    return isoparse(s) if s else None


def _np_dt(s: str) -> Optional[datetime]:
    """«dd.mm.yyyy HH:MM:SS» або «yyyy-mm-dd HH:MM:SS» (Київ) → aware UTC."""
    for fmt in ("%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y %H:%M:%S"):
        try:
            return KYIV.localize(datetime.strptime(s.strip(), fmt)).astimezone(pytz.utc)
        except (ValueError, AttributeError):
            continue
    return None


def _at(d, t: time) -> datetime:
    return KYIV.localize(datetime.combine(d, t)).astimezone(pytz.utc)


def plan_slot(received: datetime, client_last: Optional[datetime], now: datetime) -> tuple:
    """→ (slot, reason): slot ∈ {"morning", "evening", None}; None з причиною, якщо не пишемо / ще рано."""
    rd = received.astimezone(KYIV).date()
    deadline = (client_last + timedelta(hours=WINDOW_H) - timedelta(minutes=SAFETY_MIN)) if client_last else None
    m_from, m_to = _at(rd + timedelta(days=1), MORNING[0]), _at(rd + timedelta(days=1), MORNING[1])
    e_from, e_to = _at(rd, EVENING[0]), _at(rd, EVENING[1])
    morning_ok = deadline is None or deadline >= m_from
    if morning_ok:
        if now < m_from:
            return None, "чекаємо ранку"
        if now <= m_to:
            return "morning", "наступного дня"
        return None, "ранкове вікно пропущено"
    # до ранку вікно закриється → вечір дня отримання
    if received > e_to or deadline < e_from:
        return None, "вікно Instagram закриється раніше"
    if now < e_from:
        return None, "чекаємо 19:00"
    if now <= min(e_to, deadline):
        return "evening", "вечір дня отримання (вікно закривається)"
    return None, "вечірнє вікно пропущено"


# ---------- журнал ----------

def _db():
    from src.database.supabase_client import get_client
    return get_client()


def logged_orders(ids: list) -> set:
    out = set()
    for i in range(0, len(ids), 200):
        res = _db().table("after_delivery_log").select("order_id").in_("order_id", ids[i:i + 200]).execute()
        out |= {r["order_id"] for r in (res.data or [])}
    return out


def sent_counts() -> dict:
    """chat_id → скільки разів «Як вам догляд?» уже надсилали (для повторного варіанта тексту)."""
    out, off = {}, 0
    while True:
        res = _db().table("after_delivery_log").select("chat_id").eq("sent_ok", True).range(off, off + 999).execute()
        rows = res.data or []
        for r in rows:
            if r.get("chat_id"):
                out[r["chat_id"]] = out.get(r["chat_id"], 0) + 1
        if len(rows) < 1000:
            return out
        off += 1000


def recent_sent(days: int) -> tuple:
    """→ (чати, замовлення), за якими вже питали за останні days днів. Посторінково: Supabase віддає ≤1000 рядків."""
    since = (datetime.now(pytz.utc) - timedelta(days=days)).isoformat()
    chats, orders, off = set(), set(), 0
    while True:
        res = _db().table("after_delivery_log").select("order_id,chat_id").eq("sent_ok", True).gte("sent_at", since) \
            .order("order_id").range(off, off + 999).execute()
        rows = res.data or []
        chats |= {r["chat_id"] for r in rows if r.get("chat_id")}
        orders |= {str(r["order_id"]) for r in rows}
        if len(rows) < 1000:
            return chats, orders
        off += 1000


def manager_asked(msgs: list, created: datetime, now: datetime) -> Optional[str]:
    """Менеджерка вручну питала «як вам …»: після цього замовлення або за останні REPEAT_DAYS днів → причина пропуску."""
    asked = [_ts(x["createdAt"]) for x in msgs
             if x.get("createdAt") and x.get("managerName") and ASKED.search(x.get("text") or "")]
    if any(t > created for t in asked):
        return "менеджерка вже питала «як вам»"
    if any(now - t < timedelta(days=REPEAT_DAYS) for t in asked):
        return "менеджерка питала менше 3 місяців тому"
    return None


def log_row(row: dict):
    _db().table("after_delivery_log").upsert(row, on_conflict="order_id").execute()


# ---------- Нова Пошта ----------

async def np_receipts(docs: list) -> dict:
    """docs: [(ttn, phone)] → {ttn: (status_code, received_at|None)}."""
    from src.config import settings
    from src.novaposhta.client import NovaPooshtaClient
    accs = settings.NP_ACCOUNTS
    if not accs:
        return {}
    np = NovaPooshtaClient(accs[0]["key"])
    out = {}
    try:
        for i in range(0, len(docs), 100):
            part = [{"DocumentNumber": t, "Phone": p or ""} for t, p in docs[i:i + 100]]
            data = await np._call("TrackingDocument", "getStatusDocuments", {"Documents": part})
            for d in data.get("data", []):
                out[str(d.get("Number"))] = (str(d.get("StatusCode")), _np_dt(d.get("RecipientDateTime") or ""))
    finally:
        await np.client.aclose()
    return out


# ---------- основний прохід ----------

ASKED = re.compile(r"як\s+вам\s+(\w+\s+)?(догляд|засоб|крем|маск|сироват|тонер|кушон|гель|пінк|есенц|набір|флюїд|олі|патч|пілінг|spf)"
                   r"|чи\s+все\s+підійшло|чи\s+сподобал\w*\s+(засоб|догляд|крем)", re.I)
SYSTEM_TEXT = re.compile(r"^\s*(чек|фіскальний чек|ттн|номер ттн|ваше замовлення|замовлення №)", re.I)


def is_talk(m: dict, uid) -> bool:
    """Жива переписка: повідомлення клієнтки або менеджерки-людини (не автоматичні чеки/ТТН)."""
    if _is_client(m, uid):
        return True
    return bool(m.get("managerName")) and not SYSTEM_TEXT.search(m.get("text") or "")

def _is_client(m: dict, uid) -> bool:
    if uid is not None and m.get("sentBy") is not None:
        return str(m.get("sentBy")) == str(uid)
    return not m.get("managerName")


# ---------- замовлення без чату: шукаємо існуючий чат Viber / Telegram (рішення власника 03.12) ----------

WINDOW_SOURCES = {"instagram", "facebook"}   # лише тут діє ~6-денне вікно
STAFF = ("кокшаров", "тумаш", "чернявськ", "кириченк")  # замовлення співробітниць не чіпаємо


def _digits(s) -> str:
    return re.sub(r"\D", "", s or "")


def _name_tokens(s) -> set:
    s = (s or "").lower().replace("ʼ", "'").replace("’", "'")
    return set(re.findall(r"[a-zа-яіїєґ']{2,}", s))


async def load_private_chats(sc) -> dict:
    """{"viber": {phone9: [chat]}, "tg": [chat]} — усі чати Viber Private і Telegram Private."""
    out = {"viber": {}, "tg": []}
    for src in ("viber_private", "telegram_private"):
        skip = 0
        while True:
            r = await sc._get_with_retry(f"{sc.base_url}/chats", params={"initialSource": src, "limit": 50, "skip": skip})
            d = r.get("data") or []
            for c in d:
                if src == "viber_private":
                    for f in ("userNickName", "userName"):
                        ph = _digits(c.get(f))
                        if len(ph) >= 9:
                            out["viber"].setdefault(ph[-9:], []).append(c)
                            break
                else:
                    out["tg"].append(c)
            if len(d) < 50:
                break
            skip += 50
    return out


async def find_chat(sc, o: dict, idx: dict) -> tuple:
    """→ (chat_id, match) для замовлення без chatId; (None, причина) якщо не знайшли."""
    cl = o.get("client") or {}
    ph = _digits(cl.get("phone"))[-9:]
    vib = idx["viber"].get(ph) if len(ph) == 9 else None
    if vib:
        best = max(vib, key=lambda c: c.get("lastMessageCreatedAt") or "")
        return best["id"], "viber:phone"
    nt = _name_tokens(cl.get("fullname"))
    created = _ts(o.get("createdAt"))
    why = "немає чату"
    if len(nt) >= 2:
        cand = [c for c in idx["tg"] if len(nt & _name_tokens(c.get("userName"))) >= 2]
        if len(cand) == 1 and created:
            # перевірка: у чаті є повідомлення менеджерки в дні цього замовлення
            msgs = await _chat_msgs(sc, idx, cand[0]["id"])
            if any(m.get("managerName") and m.get("createdAt")
                   and created - timedelta(days=1) <= _ts(m["createdAt"]) <= created + timedelta(days=4) for m in msgs):
                return cand[0]["id"], "telegram:name"
            why = "Telegram за іменем не підтвердився"
        elif len(cand) > 1:
            why = "кілька чатів Telegram з таким ім'ям"
    # телефон клієнтки в тексті листування Telegram у дні замовлення (−1…+2 дні)
    if len(ph) == 9 and created:
        lo, hi = created - timedelta(days=1), created + timedelta(days=2)
        hits = []
        for c in idx["tg"]:
            last = _ts(c.get("lastMessageCreatedAt"))
            if not last or last < lo:
                continue
            msgs = await _chat_msgs(sc, idx, c["id"])
            if any(m.get("createdAt") and lo <= _ts(m["createdAt"]) <= hi and ph in _digits(m.get("text"))
                   for m in msgs):
                hits.append(c["id"])
        if len(hits) == 1:
            return hits[0], "telegram:phone-in-chat"
        if len(hits) > 1:
            why = "телефон є в кількох чатах Telegram"
    return None, why


async def _chat_msgs(sc, idx: dict, chat_id: str) -> list:
    """Повідомлення чату з кешем на один запуск (щоб не тягнути той самий чат для кожного замовлення)."""
    cache = idx.setdefault("msgs", {})
    if chat_id not in cache:
        cache[chat_id] = await sc.get_chat_messages(chat_id)
        await asyncio.sleep(0.3)
    return cache[chat_id]


async def previous_orders(sc, o: dict) -> list:
    """Попередні (не скасовані) замовлення клієнтки за телефоном — уся історія."""
    phone = ((o.get("client") or {}).get("phone") or "").strip()
    if not phone:
        return []
    out, skip = [], 0
    while True:
        d = await sc._get_with_retry(f"{sc.base_url}/orders", {"phone": phone, "limit": 50, "skip": skip})
        rows = d.get("data") or []
        out += rows
        if not rows or len(out) >= (d.get("count") or 0) or skip > 500:
            break
        skip += 50
    created = o.get("createdAt") or ""
    return [x for x in out if str(x.get("id")) != str(o.get("id")) and (x.get("createdAt") or "") < created
            and not any(w in (((x.get("status") or {}).get("title")) or "").lower() for w in CANCEL_WORDS)]


def new_items(o: dict, prev: list, now: datetime) -> tuple:
    """→ (позиції для питання | None якщо не пишемо, причина)."""
    items = order_items(o)
    if not prev:
        return items, "перше замовлення"
    last = max((_ts(x.get("createdAt")) for x in prev if x.get("createdAt")), default=None)
    if last and now - last > timedelta(days=OLD_CLIENT_DAYS):
        return items, "давно не замовляла"
    known = set()
    for x in prev:
        for p in (x.get("offers") or x.get("products") or []):
            known |= item_keys(p)
    fresh = [p for p in items if not (item_keys(p) & known)]
    if not fresh:
        return None, "повторне: засоби вже знайомі"
    return fresh, "є нові засоби"


async def run(now: Optional[datetime] = None, notify: bool = True, dry: bool = False,
              max_sends: int = MAX_SENDS_PER_RUN, only_order: Optional[str] = None) -> dict:
    from src.sitniks.client import SitniksClient

    m = mode()
    now = now or datetime.now(pytz.utc)
    stats = {"mode": m, "orders": 0, "received": 0, "reasons": {}, "A": [], "B": [], "skip": [], "errors": []}
    if m == "off":
        return stats
    sc = SitniksClient()
    try:
        orders = await sc.get_orders(now - timedelta(days=LOOKBACK_DAYS), now + timedelta(days=1))
        stats["orders"] = len(orders)
        cand = []
        for o in orders:
            d = o.get("delivery") or {}
            st = ((o.get("status") or {}).get("title") or "").lower()
            if not d.get("billOfLading") or any(w in st for w in CANCEL_WORDS):
                continue
            if any(w in ((o.get("client") or {}).get("fullname") or "").lower() for w in STAFF):
                continue
            if str(d.get("trackingStatusId") or "") not in RECEIVED_CODES:
                continue
            if only_order and str(o.get("orderNumber")) != str(only_order) and str(o.get("id")) != str(only_order):
                continue
            cand.append(o)
        done = logged_orders([str(o["id"]) for o in cand])
        cand = [o for o in cand if str(o["id"]) not in done]
        np = await np_receipts([(o["delivery"]["billOfLading"], (o.get("client") or {}).get("phone")) for o in cand])
        recent, recent_orders = recent_sent(REPEAT_DAYS)
        ever = sent_counts()
        idx = None
        seen_chats: set = set()
        sent = 0
        for o in cand:
            ttn = o["delivery"]["billOfLading"]
            code, received = np.get(ttn, (None, None))
            if code not in RECEIVED_CODES or not received:
                continue
            if now - received > timedelta(days=3):
                continue  # старі отримання (до запуску) не чіпаємо
            stats["received"] += 1
            cid, match = o.get("chatId"), "order"
            if not cid:
                if idx is None:
                    idx = await load_private_chats(sc)
                try:
                    cid, match = await find_chat(sc, o, idx)
                except Exception as e:  # noqa: BLE001
                    cid, match = None, f"пошук чату: {type(e).__name__}"
            base = {
                "order_id": str(o["id"]), "order_number": str(o.get("orderNumber") or ""), "chat_id": cid,
                "mode": m, "client_name": (o.get("client") or {}).get("fullname"),
                "manager": ((o.get("responsible") or {}).get("user") or {}).get("fullname"),
                "ttn": ttn, "received_at": received.isoformat(), "chat_match": match,
            }

            def final(reason: str, **kw):
                row = {**base, "decision": "skip", "reason": reason, **kw}
                stats["skip"].append(row)
                stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1
                if not dry:
                    log_row(row)

            if not cid:
                if match.startswith("пошук чату"):
                    stats["errors"].append(f"№{base['order_number']}: {match}")
                else:
                    final(match)   # чат не знайшли — логуємо, щоб не шукати повторно
                continue
            if cid in seen_chats or cid in recent:
                final("цьому чату вже писали")
                continue
            try:
                prev = await previous_orders(sc, o)
            except Exception as e:  # noqa: BLE001 — спробуємо на наступному проході
                stats["errors"].append(f"№{base['order_number']}: історія замовлень ({type(e).__name__})")
                continue
            if any(str(x.get("id")) in recent_orders for x in prev):   # та сама клієнтка в іншому чаті
                final("цій клієнтці вже писали")
                continue
            ask_items, why_items = new_items(o, prev, now)
            if ask_items is None:
                final(why_items)
                continue
            try:
                chat = await sc.get_chat(cid)
                chat = chat.get("data", chat) if isinstance(chat, dict) else {}
                msgs = await sc.get_chat_messages(cid)
            except Exception as e:  # noqa: BLE001 — спробуємо на наступному проході
                stats["errors"].append(f"№{base['order_number']}: чат не прочитався ({type(e).__name__})")
                continue
            base["source"] = chat.get("initialSource") or chat.get("source")
            uid = chat.get("userId")
            msgs = [x for x in msgs if (x.get("messageScope") or "standard") == "standard"]
            msgs.sort(key=lambda x: x.get("createdAt") or "")
            cl = [x for x in msgs if _is_client(x, uid)]
            client_last = _ts(cl[-1]["createdAt"]) if cl else None
            base["client_last_at"] = client_last.isoformat() if client_last else None
            if any(_ts(x["createdAt"]) > received for x in msgs if x.get("createdAt") and is_talk(x, uid)):
                final("після отримання вже була переписка")
                continue
            created = _ts(o.get("createdAt")) or (received - timedelta(days=7))
            asked = manager_asked(msgs, created, now)
            if asked:
                final(asked)
                continue
            window_last = client_last if base["source"] in WINDOW_SOURCES else None  # Viber/Telegram — без вікна
            slot, why = plan_slot(received, window_last, now)
            if slot is None:
                stats["reasons"][why] = stats["reasons"].get(why, 0) + 1
                if why in ("ранкове вікно пропущено", "вечірнє вікно пропущено", "вікно Instagram закриється раніше"):
                    final(why)
                continue
            seen_chats.add(cid)
            g = group_of(cid)
            # уже питали раніше (бот або менеджерка вручну до цього замовлення) — другий варіант тексту
            again = ever.get(cid, 0) or int(any(
                x.get("managerName") and x.get("createdAt") and _ts(x["createdAt"]) < created and ASKED.search(x.get("text") or "")
                for x in msgs))
            text = build_text(o, slot, ask_items, named=bool(prev), again=again, emoji=emoji_set(cid))
            row = {**base, "grp": g, "slot": slot, "decision": "send" if g == "A" else "control",
                   "reason": why, "message": text if g == "A" else None}
            if g == "A" and m == "live" and not dry and sent < max_sends:
                try:
                    if sent:
                        from src.followup.pacing import human_pause
                        await human_pause()  # правило власника: не всім одночасно
                    await sc.send_message(cid, text)
                    row.update(sent_at=datetime.now(pytz.utc).isoformat(), sent_ok=True)
                    sent += 1
                except Exception as e:  # noqa: BLE001
                    row.update(sent_ok=False, error=str(e)[:300])
                    stats["errors"].append(f"№{base['order_number']}: {str(e)[:150]}")
            if not dry:
                log_row(row)
            stats[g].append(row)
    finally:
        await sc.close()
    if notify and not dry and (stats["A"] or stats["B"] or stats["errors"]):
        await notify_text(report_text(stats, now))
    return stats


def report_text(stats: dict, now: datetime) -> str:
    from src.price_agent.agent import sitniks_link
    t = now.astimezone(KYIV).strftime("%d.%m %H:%M")
    head = "💌 «Як вам догляд?»" if stats["mode"] == "live" else "👻 «Як вам догляд?» (тіньовий режим — нічого НЕ надіслано)"
    lines = [f"{head} · {t}", f"Надіслано/в черзі: {len(stats['A'])} · контроль: {len(stats['B'])}"]
    for r in stats["A"]:
        verb = "✅" if r.get("sent_ok") else ("⚠️ помилка" if r.get("sent_ok") is False else "надіслав би")
        how = {"viber:phone": " (знайдено за телефоном)", "telegram:name": " (знайдено за іменем)",
               "telegram:phone-in-chat": " (знайдено за телефоном у переписці)"}.get(r.get("chat_match"), "")
        lines.append(f"• {verb} {r['client_name'] or '—'} · №{r['order_number']} · {r.get('source') or ''}{how} · {sitniks_link(r['chat_id'])}")
    if stats["B"]:
        lines.append("Контроль (не пишемо): " + ", ".join((r["client_name"] or "—") for r in stats["B"]))
    if stats["errors"]:
        lines.append("⚠️ " + "; ".join(stats["errors"][:5]))
    return "\n".join(lines)


async def notify_text(text: str):
    from src.price_agent.agent import notify_text as _nt
    await _nt(text)


# ---------- відповіді клієнток ----------

async def watch_replies(now: Optional[datetime] = None) -> int:
    """Клієнтка відповіла на «Як вам догляд?» і менеджерка ще не відповіла → «В роботі» + копія в «Чернетки»."""
    from src.price_agent.agent import set_status, sitniks_link
    from src.sitniks.client import SitniksClient
    now = now or datetime.now(pytz.utc)
    since = (now - timedelta(days=3)).isoformat()
    rows = _db().table("after_delivery_log").select("*").eq("sent_ok", True) \
        .is_("client_replied_at", "null").gte("sent_at", since).execute().data or []
    if not rows:
        return 0
    sc = SitniksClient()
    n = 0
    try:
        for r in rows:
            try:
                chat = await sc.get_chat(r["chat_id"])
                chat = chat.get("data", chat) if isinstance(chat, dict) else {}
                raw = await sc.get_chat_messages(r["chat_id"])
            except Exception as e:  # noqa: BLE001
                print(f"[after_delivery] watch {r['chat_id']}: {type(e).__name__}", flush=True)
                continue
            uid = chat.get("userId")
            sent_at = _ts(r["sent_at"])
            msgs = [x for x in raw if (x.get("messageScope") or "standard") == "standard" and x.get("createdAt")]
            after = sorted((x for x in msgs if _ts(x["createdAt"]) > sent_at + timedelta(seconds=5)),
                           key=lambda x: x["createdAt"])
            replies = [x for x in after if _is_client(x, uid)]
            if not replies:
                continue
            first = replies[0]
            human_after = [x for x in after if not _is_client(x, uid) and x.get("managerName")
                           and _ts(x["createdAt"]) >= _ts(first["createdAt"])]
            ok = None
            if not human_after:
                ok = await set_status(sc, r["chat_id"], REPLY_STATUS)
            _db().table("after_delivery_log").update(
                {"client_replied_at": first["createdAt"], "status_set": ok}).eq("order_id", r["order_id"]).execute()
            text = " / ".join((x.get("text") or "[вкладення]") for x in replies[:3])[:600]
            await notify_text(f"💬 Відповідь на «Як вам догляд?»\n👤 {r['client_name'] or '—'} · №{r['order_number']}"
                              f" · менеджерка {r['manager'] or '—'}\n«{text}»\n"
                              f"{'Статус → «В роботі»' if ok else ('менеджерка вже відповіла' if human_after else '⚠️ статус не змінено')}\n"
                              f"🔗 {sitniks_link(r['chat_id'])}")
            n += 1
    finally:
        await sc.close()
    return n


async def after_delivery_job():
    try:
        res = await run()
        print(f"[after_delivery] {res['mode']} orders={res['orders']} received={res['received']} "
              f"A={len(res['A'])} B={len(res['B'])} reasons={res['reasons']}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[after_delivery] FAILED: {e}", flush=True)


async def after_delivery_watch_job():
    try:
        n = await watch_replies()
        if n:
            print(f"[after_delivery] replies={n}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[after_delivery] watch FAILED: {e}", flush=True)
