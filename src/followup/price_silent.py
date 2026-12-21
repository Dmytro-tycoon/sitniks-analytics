"""Автодотиск «спитала ціну й замовкла» (Instagram skin.one.ua) — A/B-тест.

Погоджено з власником 27.11.2026:
- кандидат = новий IG-чат, клієнтка спитала ціну, менеджерка надіслала опис/ціни,
  далі тиша, замовлення немає, немає відмови, і чат не в інших дотисках (−10% / реквізити);
- половина кандидатів (група A) отримує ОДНЕ повідомлення, група B — контроль (нічого);
- одне повідомлення на чат назавжди; лише 10:00–20:00 Київ; лише в межах 22 год від
  останнього повідомлення клієнтки (24-годинне вікно Instagram);
- текст затверджений власником (див. TEXT_*).

Режими (env FOLLOWUP_MODE): off | shadow (за замовчуванням: нічого не надсилає, лише
журнал + звіт власнику в Telegram) | live (надсилає групі A).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

import pytz

KYIV = pytz.timezone("Europe/Kiev")
IG_OWNER = "skin.one.ua"

MIN_SILENCE_H = 3      # чекаємо щонайменше 3 год після останньої відповіді менеджерки
MAX_SINCE_CLIENT_H = 22  # і не пізніше 22 год від останнього повідомлення клієнтки
MAX_CLIENT_MSGS = 4    # довгі консультації — не «лише ціна»
SEND_HOURS = (10, 20)  # [з, до) за Києвом
MAX_SENDS_PER_RUN = 40

TEXT_NAMED = "Добрий день! 🌿 {day} ви цікавились {product}. Хочете, підкажу, чи підійде цей засіб саме вам?"
TEXT_GENERIC = "Добрий день! 🌿 {day} ви цікавились нашим доглядом. Хочете, підкажу, чи підійде він саме вам?"

# власник 21.12.2026: «підкажу, чи підійде?» не дало продажів (1 замовлення проти 1 у контролі) —
# замість питання даємо конкретну пропозицію з об'ємом і ціною з картки менеджерки
OFFER_SMALL = ("Добрий день! 🌿 {day} ви цікавились {product}. Для першого знайомства раджу {vol} за {price} грн – "
               "так зручно спробувати, чи підійде засіб саме вам 😊 Оформити для вас?")
OFFER_SINGLE = ("Добрий день! 🌿 {day} ви цікавились {product} – {vol} за {price} грн. "
                "Оформити для вас чи підібрати інший варіант? 😊")
OFFER_TWO_SMALL = ("Добрий день! 🌿 {day} ви цікавились нашим доглядом. Для першого знайомства раджу менші об'єми: "
                   "{a} {va} за {pa} грн і {b} {vb} за {pb} грн, разом {total} грн 😊 Оформити для вас обидва чи почнемо з одного?")
# власник 21.12: не перелічувати обидва, а радити один — той, що є в меншому об'ємі (інакше дешевший)
OFFER_TWO = ("Добрий день! 🌿 {day} ви цікавились нашим доглядом. Для першого знайомства раджу почати з одного засобу: "
             "{a} {va} за {pa} грн 😊 Оформити його для вас чи одразу обидва?")
# два засоби одного типу (два креми для обличчя) — це вибір, а не комплект
OFFER_ALT = ("Добрий день! 🌿 {day} ви цікавились нашим доглядом. Можна почати з одного засобу: {a} {va} за {pa} грн "
             "або {b} {vb} за {pb} грн 😊 Який варіант оформити для вас?")
OFFER_SET = ("Добрий день! 🌿 {day} ви цікавились нашим доглядом. Для першого знайомства можна взяти всі засоби "
             "в найменших об'ємах, разом {total} грн 😊 Оформити для вас усе чи почнемо з одного засобу?")
OFFER_KIT = ("Добрий день! 🌿 {day} ви цікавились набором за {price} грн. "
             "Оформити для вас набір чи почнемо з одного засобу? 😊")
OFFER_NONE = "Добрий день! 🌿 {day} ви цікавились {product}. Підказати, з якого варіанту краще почати? 😊"

PRICE_Q = re.compile(r"ц[іiи]н|скільки|скiльки|вартіст|вартує|прайс|почому|сколько|стоимост|price", re.I)
PRICE_A = re.compile(r"\d[\d\s.,]*\s*(грн|₴|uah|гривень)", re.I)
OTHER_FLOW = re.compile(r"знижк\w*\s+10\s*%|10\s*%\s*знижк|−\s*10\s*%|-\s*10\s*%|реквізит|iban|\bUA\d{10,}|оплат|передоплат|передплат|privat24|переказ|карт[ауи] для", re.I)
REFUSAL = re.compile(
    r"^\s*(?:(?:а|ой|та|та\s+ні|дякую)[,\s]+)?(ні|нi|нет)\b|шукаю\s+саме|не\s+треба|не\s+потрібно|не\s+цікав|подума|дорого|пізніше|поки\s+(що\s+)?(дякую|ні)\b|наразі\s+(дякую|ні)\b|після\s+зарплат|не\s+зараз|не\s+на\s+часі",
    re.I,
)
AGREED = re.compile(r"^\s*так\b|бажаю|хочу\s+замов|замовля|оформ|беру\b|давайте", re.I)


# клієнтка подякувала, ми вже попрощались — не турбуємо
CLOSED = re.compile(r"^\W*(гаразд\W+)?(звертайтес|звертайтеся|навзаєм|будь\s+ласка\W*$|пишіть,?\s+якщо)", re.I)


BYE = re.compile(r"^\W*(щиро\s+|дуже\s+)?дякую(\s+(гарно|дуже|вам|щиро|за\s+(відповідь|інформацію)))*\W*$", re.I)


def mode() -> str:
    m = (os.getenv("FOLLOWUP_MODE") or "shadow").strip().lower()
    return m if m in ("off", "shadow", "live") else "shadow"


def group_of(chat_id: str) -> str:
    """Стабільний випадковий поділ: A — надсилаємо, B — контроль."""
    return "A" if int(hashlib.sha1(chat_id.encode()).hexdigest(), 16) % 2 == 0 else "B"


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _is_manager(m: dict, user_id=None) -> bool:
    """Наше повідомлення. Агент «Ціна?» пише через API без managerName, тому надійно — sentBy != клієнтка (21.12)."""
    if user_id and m.get("sentBy"):
        return m["sentBy"] != user_id
    return bool(m.get("managerName"))


@dataclass
class Verdict:
    ok: bool
    reason: str
    client_last: Optional[datetime] = None
    manager_last: Optional[datetime] = None
    manager_texts: list = field(default_factory=list)


def classify(msgs: list, has_order: bool, now: datetime, user_id=None) -> Verdict:
    """Чи підходить чат для дотиску саме зараз. msgs — повідомлення чату (будь-який порядок)."""
    msgs = sorted((m for m in msgs if (m.get("messageScope") or "standard") == "standard"),
                  key=lambda m: m.get("createdAt") or "")
    if has_order:
        return Verdict(False, "має замовлення")
    cl = [m for m in msgs if not _is_manager(m, user_id)]
    mg = [m for m in msgs if _is_manager(m, user_id)]
    if not mg:
        return Verdict(False, "менеджерка не відповідала")
    if not cl:
        return Verdict(False, "клієнтка нічого не писала")
    if not _is_manager(msgs[-1], user_id):
        return Verdict(False, "останнє повідомлення від клієнтки")
    if len(cl) > MAX_CLIENT_MSGS:
        return Verdict(False, "довга переписка (консультація)")
    ctexts = [(m.get("text") or "") for m in cl]
    mtexts = [(m.get("text") or "") for m in mg]
    if not any(PRICE_Q.search(t) for t in ctexts):
        return Verdict(False, "не питала ціну")
    if not (any(PRICE_A.search(t) for t in mtexts) or any(m.get("attachments") for m in mg)):
        return Verdict(False, "ціну не надіслали")
    if any(OTHER_FLOW.search(t) for t in mtexts):
        return Verdict(False, "інший дотиск (−10% / реквізити)")
    if any(REFUSAL.search(t) for t in ctexts):
        return Verdict(False, "відмова / «подумаю»")
    if any(AGREED.search(t) for t in ctexts):
        return Verdict(False, "погодилась — веде менеджерка")
    after = [m.get("text") or "" for m in mg if m["createdAt"] > cl[-1]["createdAt"]]
    if BYE.search(ctexts[-1]) and not any("?" in t or PRICE_A.search(t) for t in after):
        return Verdict(False, "подякувала й попрощались")   # «Дякую гарно» → «🙂»
    if re.search(r"дякую", ctexts[-1], re.I) and "?" not in ctexts[-1] and any(
            CLOSED.search(m.get("text") or "") for m in mg if m["createdAt"] > cl[-1]["createdAt"]):
        return Verdict(False, "подякувала й попрощались")
    client_last = _ts(cl[-1]["createdAt"])
    manager_last = _ts(mg[-1]["createdAt"])
    v = Verdict(False, "", client_last, manager_last, mtexts)
    if now - manager_last < timedelta(hours=MIN_SILENCE_H):
        v.reason = "ще рано (<3 год тиші)"
        return v
    if now - client_last > timedelta(hours=MAX_SINCE_CLIENT_H):
        v.reason = "вікно 22 год минуло"
        return v
    v.ok, v.reason = True, "кандидат"
    return v


def day_word(client_last: datetime, now: datetime) -> str:
    return "Сьогодні" if client_last.astimezone(KYIV).date() == now.astimezone(KYIV).date() else "Вчора"


def render(product: Optional[str], client_last: datetime, now: datetime) -> str:
    day = day_word(client_last, now)
    if product:
        return TEXT_NAMED.format(day=day, product=product)
    return TEXT_GENERIC.format(day=day)


# ---------- назва засобу (орудний відмінок) ----------

_PRODUCT_PROMPT = (
    "Нижче повідомлення менеджерки магазину косметики клієнтці в Instagram. "
    "Визнач ОДИН засіб, про ціну якого йдеться. Поверни тільки JSON "
    '{"product": "<коротка назва в орудному відмінку, щоб читалось «ви цікавились …», '
    'напр. «кремом з вітаміном К USOLAB» або «сироваткою Azulene Cica»>"} '
    'або {"product": null}, якщо засобів кілька чи назва незрозуміла. Не вигадуй.'
)


async def extract_product(manager_texts: list) -> Optional[str]:
    """Назва засобу через Claude; будь-яка помилка → None (тоді загальний текст)."""
    from src.config import settings
    if not settings.ANTHROPIC_API_KEY:
        return None
    text = "\n---\n".join(t for t in manager_texts if t.strip())[:6000]
    if not text:
        return None
    try:
        from anthropic import AsyncAnthropic
        client = AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY)
        resp = await client.messages.create(
            model="claude-opus-5-5",
            max_tokens=1024,
            output_config={"effort": "low"},
            system=_PRODUCT_PROMPT,
            messages=[{"role": "user", "content": text}],
        )
        if resp.stop_reason == "refusal":
            return None
        raw = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
        m = re.search(r"\{.*\}", raw, re.S)
        name = (json.loads(m.group(0)).get("product") if m else None) or None
        if name and 2 <= len(name) <= 90 and "\n" not in name:   # 21.12: «омолоджуючим кремом для очей Bio Renaturation Repair Eye Cream» = 62
            name = re.sub(r"\s*\(.*?\)", "", name)
            return name.strip().strip("«»\"' ") or None
    except Exception as e:  # noqa: BLE001 — дотиск не має падати через назву
        print(f"[followup] product extraction failed: {e}")
    return None


_CARD_TAIL = re.compile(r"розпив|пакуван|об.?[єе]м|оригінал|варт|ціна|як[іи]й?\b|бажаєте|зручно", re.I)


def split_card(t: str) -> list:
    """Два засоби в одному повідомленні (опис → ціни → опис → ціни) → дві картки."""
    from src.followup.silent_mid import VOL_PRICE
    parts, cur, priced = [], [], False
    for line in (t or "").split("\n"):
        has = bool(VOL_PRICE.search(line))
        if priced and not has and len(line.strip()) >= 15 and not _CARD_TAIL.search(line):
            parts.append("\n".join(cur))
            cur, priced = [], False
        cur.append(line)
        priced = priced or has
    parts.append("\n".join(cur))
    out: list = []
    for x in parts:
        if out and (len(x.strip()) < 80 or not VOL_PRICE.search(x)):
            out[-1] += "\n" + x      # хвіст без власної ціни — частина попередньої картки
        else:
            out.append(x)
    return out


def price_cards(texts: list) -> list:
    """Картки з цінами без повторів (та сама картка від агента «Ціна?» і від менеджерки = одна)."""
    from src.followup.silent_mid import VOL_PRICE
    out: dict = {}
    for t in (c for x in texts for c in split_card(x)):
        if len(t or "") >= 80 and VOL_PRICE.search(t):
            out[re.sub(r"\W+", "", t.lower())[:40]] = t
    return list(out.values())


# власник 21.12: крем з вітаміном К USOLAB (U-23) — пакування 15 мл за 725 грн закінчується, у постачальника немає →
# пропонуємо мінімальний розпив 10 мл. Ціну змінять — оновити тут (або прибрати правило, коли 15 мл повернеться).
K_PACK = (15.0, 725)
K_DECANT = (10.0, ("розпив 10 мл", 353))


def latest_item(texts: list) -> list:
    """Після картки дали коротку ціну ІНШОГО засобу («Liquid Peptides 30 мл - 5000 грн») → клієнтку цікавив він,
    картку до того не беремо. Та сама ціна, що в картці («15 мл - 765 грн»), — це той самий засіб."""
    from src.followup.silent_mid import VOL_PRICE
    pairs = lambda t: {(v, re.sub(r"\s", "", p)) for v, _, p in VOL_PRICE.findall(t or "")}
    last = max((i for i, t in enumerate(texts) if len(t or "") >= 80 and VOL_PRICE.search(t)), default=None)
    if last is None:
        return texts
    known = set().union(*(pairs(t) for t in texts[:last + 1]))

    def other(t):
        if len(re.findall(r"\d+\s*(?:мл|г)\b", t or "", re.I)) > len(pairs(t)):
            return False       # «крем 50 мл + крем 30 мл – 4010 грн» — сума за обидва, а не новий засіб
        return any(not any(v == kv and abs(int(p_) - int(kp)) <= 0.1 * int(kp) for kv, kp in known)
                   for v, p_ in pairs(t))   # той самий об'єм ±10% — та сама картка зі знижкою

    if any(other(t) for t in texts[last + 1:]):
        return texts[last + 1:]
    return texts


def small_of(texts: list) -> tuple:
    """→ (найменший об'єм, ціна, скільки різних об'ємів). Дві ціни на один об'єм (зі знижкою) — менша."""
    from src.followup.silent_mid import VOL_PRICE, _unit
    p: dict = {}
    for t in texts:
        for v, u, price in VOL_PRICE.findall(t or ""):
            k, pr = float(v.replace(",", ".")), int(re.sub(r"\s", "", price))
            if k not in p or pr < p[k][1]:
                p[k] = (f"{v} {_unit(u)}", pr)
    if not p:
        return None, None, 0
    n = len(p)
    if p.get(K_PACK[0], ("", 0))[1] == K_PACK[1]:
        del p[K_PACK[0]]
        p[K_DECANT[0]] = (K_DECANT[1][0], p.get(K_DECANT[0], K_DECANT[1])[1])
        n = max(n, 2)     # є і менший, і більший об'єм — «для першого знайомства»
    return (*p[min(p)], n)


def _same_use(a: str, b: str) -> bool:
    """Обидва засоби — креми (чи сироватки) для однієї зони: клієнтка обирає один, а не бере пару."""
    if all(re.search(r"SPF|санблок|сонцезахис", x, re.I) for x in (a, b)):
        return True
    eye = [bool(re.search(r"очей|очі|eye", x, re.I)) for x in (a, b)]
    kind = [next((k for k in ("крем", "сироватк") if k in x.lower()), x) for x in (a, b)]
    return eye[0] == eye[1] and kind[0] == kind[1]


def kit_price(texts: list) -> Optional[int]:
    """Ціна набору («Вартість: 4745 грн», «Ціна набору 4775 грн»), якщо в чаті лише одна ціна й мова про набір."""
    if not any(re.search(r"наб[оі]р|\bсет", t or "", re.I) for t in texts):
        return None
    found = {int(re.sub(r"\s", "", x)) for t in texts for x in re.findall(r"(\d[\d ]{2,6}\d)\s*(?:грн|₴)", t or "", re.I)}
    return found.pop() if len(found) == 1 else None


def _n(x: int) -> str:
    return f"{x:,}".replace(",", " ") if x >= 10000 else str(x)


async def compose(texts: list, client_last: datetime, now: datetime) -> tuple:
    """→ (назва засобу, текст, варіант): small | single | two | set | none."""
    from src.followup import silent_mid as sm

    day = day_word(client_last, now)
    texts = latest_item(texts)
    cards = price_cards(texts)
    short = [t for t in texts if t and (len(t) < 80 or (len(t) < 250 and not sm.VOL_PRICE.search(t)))]
    no_vol = any(sm.NO_VOL.search(t) for t in short)
    types = [sm.name_of(c, sm.kind_of(c) or "") for c in cards]
    if len(cards) >= 3:
        got = [small_of([c]) for c in cards]
        # сума має сенс лише для різних типів засобів, де всюди є менший об'єм
        if all(types) and len(set(types)) == len(types) and all(n > 1 for _, _, n in got) and not no_vol:
            return None, OFFER_SET.format(day=day, total=_n(sum(p for _, p, _ in got))), "set"
        return None, OFFER_NONE.format(day=day, product="нашим доглядом"), "none"
    if len(cards) == 2:
        (va, pa, na), (vb, pb, nb) = (small_of([c]) for c in cards)
        a, b = [await sm.extract_product([c], "acc") for c in cards]
        if a and b and a.lower() != b.lower() and not no_vol:
            var = "alt" if _same_use(a, b) else "two_small" if na > 1 and nb > 1 else "two"
            if var == "two" and ((nb > 1, -pb) > (na > 1, -pa)):
                a, va, pa, b, vb, pb = b, vb, pb, a, va, pa
            tpl = {"alt": OFFER_ALT, "two_small": OFFER_TWO_SMALL, "two": OFFER_TWO}[var]
            return None, tpl.format(day=day, a=a, va=va, pa=_n(pa), b=b, vb=vb, pb=_n(pb), total=_n(pa + pb)), var
        return None, OFFER_NONE.format(day=day, product="нашим доглядом"), "none"
    kit = kit_price(texts) if not cards and not any(sm.OOS.search(t) for t in short) else None
    if kit:
        return None, OFFER_KIT.format(day=day, price=_n(kit)), "kit"
    product = await extract_product(cards or texts)
    v, pr, n = small_of(cards + short)
    if v:
        fixed = sm.fix_volume((v.replace("розпив ", ""), str(pr)), short, cards + short)   # «10 мл немає» — беремо доступний
        if fixed and (fixed[0], int(fixed[1])) == ("15 мл", K_PACK[1]):
            fixed = None
        if not fixed or int(fixed[1]) != pr:
            v, pr = (fixed[0], int(fixed[1])) if fixed else (None, None)
    if product and v:
        tpl, var = (OFFER_SMALL, "small") if n > 1 else (OFFER_SINGLE, "single")
        return product, tpl.format(day=day, product=product, vol=v, price=_n(pr)), var
    if v == K_DECANT[1][0] and not cards:   # лише «15 мл - 725 грн» без назви — це крем К
        return None, OFFER_SMALL.format(day=day, product="кремом з вітаміном К", vol=v, price=_n(pr)), "small"
    if v and n == 1 and not cards:      # менеджерка надіслала лише «30 мл - 3750 грн» без назви
        return None, OFFER_SINGLE.format(day=day, product="засобом", vol=v, price=_n(pr)), "single"
    return product, OFFER_NONE.format(day=day, product=product or "нашим доглядом"), "none"


# ---------- журнал (Supabase analytics, таблиця followup_log) ----------

def _db():
    from src.database.supabase_client import get_client
    return get_client()


def logged_chat_ids(chat_ids: list) -> set:
    if not chat_ids:
        return set()
    res = _db().table("followup_log").select("chat_id").in_("chat_id", chat_ids).execute()
    return {r["chat_id"] for r in (res.data or [])}


def log_row(row: dict):
    _db().table("followup_log").upsert(row, on_conflict="chat_id").execute()


# ---------- запуск ----------

async def run(now: Optional[datetime] = None, notify: bool = True, dry: bool = False) -> dict:
    """Один прохід: знайти кандидатів, записати в журнал, (live) надіслати групі A, звіт власнику.
    dry=True — лише показати кандидатів: без годин роботи, журналу, відправки і звіту."""
    from src.sitniks.client import SitniksClient

    m = mode()
    now = now or datetime.now(pytz.utc)
    if m == "off":
        return {"mode": m, "skipped": "off"}
    h = now.astimezone(KYIV).hour
    if not dry and not (SEND_HOURS[0] <= h < SEND_HOURS[1]):
        return {"mode": m, "skipped": f"поза годинами ({h}:00)"}

    sc = SitniksClient()
    stats: dict = {"mode": m, "checked": 0, "reasons": {}, "A": [], "B": [], "errors": []}
    try:
        chats = await sc.get_all_chats(now - timedelta(hours=48), now, by_first_message=True)
        chats = [c for c in chats if c.get("ownerName") == IG_OWNER and c.get("initialSource") == "instagram"]
        # дешевий префільтр за часом останнього повідомлення чату
        chats = [c for c in chats if c.get("lastMessageCreatedAt")
                 and timedelta(hours=MIN_SILENCE_H) <= now - _ts(c["lastMessageCreatedAt"]) <= timedelta(hours=MAX_SINCE_CLIENT_H + 2)]
        done = logged_chat_ids([c["id"] for c in chats])
        chats = [c for c in chats if c["id"] not in done]
        with_order: set = set()
        if chats:
            orders = await sc.get_orders(now - timedelta(days=3), now + timedelta(days=1))
            with_order = {o.get("chatId") for o in orders if o.get("chatId")}
        sent = 0
        for c in chats:
            stats["checked"] += 1
            msgs = await sc.get_chat_messages(c["id"])
            v = classify(msgs, c["id"] in with_order, now, c.get("userId"))
            stats["reasons"][v.reason] = stats["reasons"].get(v.reason, 0) + 1
            if not v.ok:
                continue
            g = group_of(c["id"])
            product, text, _ = await compose(v.manager_texts, v.client_last, now) if g == "A" else (None, "", "")
            row = {
                "chat_id": c["id"], "mode": m, "grp": g,
                "manager": c.get("assignedManagerName"), "client_name": c.get("userName"),
                "user_id": c.get("userId"), "product": product, "message": text or None,
                "client_last_at": v.client_last.isoformat(), "manager_last_at": v.manager_last.isoformat(),
                "found_at": now.isoformat(), "sent_at": None, "sent_ok": None, "error": None,
            }
            if not dry and m == "live" and g == "A" and sent < MAX_SENDS_PER_RUN:
                try:
                    if sent:
                        from src.followup.pacing import human_pause
                        await human_pause()  # правило власника: не всім одночасно
                    await sc.send_message(c["id"], text)
                    row.update(sent_at=datetime.now(pytz.utc).isoformat(), sent_ok=True)
                    sent += 1
                except Exception as e:  # noqa: BLE001
                    row.update(sent_ok=False, error=str(e)[:300])
                    stats["errors"].append(f"{c['id']}: {e}")
            if not dry:
                log_row(row)
            stats[g].append(row)
    finally:
        await sc.close()

    if notify and not dry and (stats["A"] or stats["B"] or stats["errors"]):
        await _notify(stats, now)
    return stats


def report_text(stats: dict, now: datetime) -> str:
    t = now.astimezone(KYIV).strftime("%d.%m %H:%M")
    live = stats["mode"] == "live"
    head = "🟢 Автодотиск" if live else "👻 Автодотиск (тіньовий режим — нічого НЕ надіслано)"
    lines = [f"{head} · {t}",
             f"Перевірено чатів: {stats['checked']} · група A: {len(stats['A'])} · контроль B: {len(stats['B'])}"]
    for r in stats["A"]:
        verb = "надіслано" if r.get("sent_ok") else ("помилка" if r.get("sent_ok") is False else "надіслав би")
        lines.append(f"\n• {r['client_name'] or '—'} (менеджерка {r['manager'] or '—'}) — {verb}:\n  «{r['message']}»")
    if stats["B"]:
        lines.append("\nКонтроль (нічого не пишемо): " + ", ".join((r["client_name"] or "—") for r in stats["B"]))
    if stats["errors"]:
        lines.append("\n⚠️ Помилки: " + "; ".join(stats["errors"][:5]))
    return "\n".join(lines)[:3900]


async def _notify(stats: dict, now: datetime):
    try:
        from src.config import settings
        from src.telegram_bot.bot import bot
        chat = settings.TELEGRAM_SHADOW_CHAT_ID or settings.TELEGRAM_LEADERSHIP_CHAT_ID
        if chat:
            await bot.send_message(chat, report_text(stats, now))
    except Exception as e:  # noqa: BLE001
        print(f"[followup] notify failed: {e}")


async def followup_job():
    try:
        res = await run()
        print(f"[followup] {res.get('mode')} checked={res.get('checked')} A={len(res.get('A', []))} "
              f"B={len(res.get('B', []))} {res.get('skipped', '')} reasons={res.get('reasons')}")
    except Exception as e:  # noqa: BLE001
        print(f"[followup] FAILED: {e}")
