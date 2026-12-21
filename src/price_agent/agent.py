"""Агент «Ціна?» для Facebook (пілот з 01.12.2026) і Instagram (з 03.12.2026), погоджено з власником.

Правила (власник 01.12.2026):
- лише Facebook; лише НОВІ чати з реклами, де клієнтка питає ціну (питання йде ПІСЛЯ
  службового повідомлення з назвою реклами, яке Sitniks показує першим);
- відповідає одразу, лише 07:30–23:00 Київ; уночі нічого;
- відповідь = «Вітаю 🤍» + картка товару (текст з цінами + фото) + питання з вибором;
  картку агент бере з ОСТАННЬОЇ відповіді менеджерки на питання про ціну з тієї ж реклами
  (таблиця price_agent_cards) — якщо картки немає, не відповідає (чат менеджерці);
- менеджерка вже відповіла — агент мовчить;
- A/B: група A — агент, група B — контроль (як зараз, менеджерки);
- режими PRICE_AGENT_MODE: off | shadow (за замовчуванням: нічого не надсилає, журнал +
  звіт власнику) | live (надсилає групі A).

Без вебхука: кожні POLL_SEC секунд ОДИН запит /chats (лише нові Facebook-чати за 20 хв),
повідомлення тягнемо лише для чатів, що ще чекають рішення.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import contextvars
import re
from datetime import datetime, timedelta
from typing import Optional

import pytz

KYIV = pytz.timezone("Europe/Kiev")
POLL_SEC = 10
HOURS = ((7, 30), (23, 0))   # [з, до) за Києвом (з 03.12.2026: 07:30–23:00, рішення власника)
NEW_CHAT_WINDOW_MIN = 20     # які чати вважаємо «новими» для опитування
CATCHUP_UNTIL = (9, 0)       # нічний «наздогін» (чати після 23:00) — лише в перший прохід дня до 09:00
WAIT_QUESTION_MIN = 4        # скільки чекаємо питання після назви реклами
GREETING = "Вітаю 🤍"
Q_DECANT = "Бажаєте спробувати менший обʼєм чи відразу повний? 🙂"
Q_SINGLE = "Хочете, підкажу, чи підійде цей засіб саме вашій шкірі? 🙂"
Q_COMBO = "Бажаєте спробувати обидва засоби чи почнемо з одного? 🙂"

PRICE_Q = re.compile(r"\bц[іiиеe]н|почём|вартіст|вартує|скільки\s+кошту|скiльки|сколько|стоимост|прайс|почому|по\s+чому|price", re.I)
PRICE_IN_TEXT = re.compile(r"\d[\d\s.,]*\s*(грн|₴|uah)", re.I)
ML = re.compile(r"(\d+)\s*(мл|ml)", re.I)


SRC_NAME = {"facebook": "Facebook", "instagram": "Instagram"}

# ---------- «Хочу Догляд!» (власник 10.12.2026) ----------
# Агент відповідає ОДИН раз на кнопку «Хочу Догляд!»; будь-яка наступна репліка клієнтки → менеджерці
# (та сама передача, що й у «Ціна?»). Рішення власника 11.12: ЛИШЕ питання, без картки засобу з реклами
# (історія 10.11–07.12, 1 696 чатів: питання 6,7% замовлень vs картка 4,6%). Тест 50/50 скасовано.
# Режим DG_AGENT_MODE: off | shadow (за замовчуванням) | live.
DG = re.compile(r"^\s*((добр\w+\s+(день|дня|ранку|ранок|вечора|вечір)|вітаю|привіт\w*|здравствуйте)\W+)?хочу\s+догляд\W*$", re.I)
DG_NEUTRAL = re.compile(r"^\s*(\+|так|да|вітаю|привіт\w*|здравствуйте|добр\w+\s+(день|дня|ранку|вечора|вечір))\W*$", re.I)
WAIT_DG_SEC = 20             # власник 10.12: 20 с (+до 10 с опитування) — чекаємо, чи не допише клієнтка (ціна → «Ціна?», інше → менеджерці)
TEXT_DG_Q = ("З радістю допоможу підібрати догляд 🤍 Підкажіть, будь ласка, що найбільше вас турбує? "
             "(чутливість / вікові зміни / сухість / пігментація / висипи / інше)")


def dg_mode() -> str:
    m = (os.getenv("DG_AGENT_MODE") or "shadow").strip().lower()
    return m if m in ("off", "shadow", "live") else "shadow"


def dg_variant(chat_id: str) -> str:
    """Власник 11.12: завжди питання (тест 50/50 з карткою скасовано)."""
    return "question"


def is_ad_echo(t: str, title: str) -> bool:
    """Службовий текст Sitniks із назвою реклами (у Facebook назва повторюється двічі) або пересланий пост."""
    k, tk = ad_key(title)[:30], ad_key(t)
    return bool(k and k in tk) or (len(t) > 250 and bool(PRICE_IN_TEXT.search(t)))


def dg_state(texts: list) -> str:
    """'dg' — лише «Хочу Догляд!» (+ нейтральні «+», «Так», привітання); 'other' — клієнтка написала своє; '' — нічого."""
    meaningful = [t for t in texts if t and not DG_NEUTRAL.match(t)]
    if not meaningful:
        return ""
    return "dg" if all(DG.match(t) for t in meaningful) else "other"


def dg_reply(variant: str, card: Optional[dict]) -> tuple:
    """→ (кроки, фактичний варіант). Власник 11.12: лише привітання + питання, картку не надсилаємо."""
    return [{"text": GREETING}, {"text": TEXT_DG_Q}], "question"


def sources() -> list:
    """PRICE_AGENT_SOURCES: «facebook,instagram» (Instagram підключено 03.12.2026 за рішенням власника)."""
    raw = os.getenv("PRICE_AGENT_SOURCES") or "facebook,instagram"
    return [x.strip() for x in raw.split(",") if x.strip() in SRC_NAME] or ["facebook"]


def mode() -> str:
    m = (os.getenv("PRICE_AGENT_MODE") or "shadow").strip().lower()
    return m if m in ("off", "shadow", "live") else "shadow"


def control_pct() -> int:
    """Частка контрольної групи B (агент не відповідає). Рішення власника 03.12.2026: 0 — відповідаємо всім."""
    try:
        return max(0, min(100, int(os.getenv("PRICE_AGENT_CONTROL_PCT", "0"))))
    except ValueError:
        return 0


def group_of(chat_id: str) -> str:
    return "B" if int(hashlib.sha1(("pa:" + chat_id).encode()).hexdigest(), 16) % 100 < control_pct() else "A"


def ad_key(title: str) -> str:
    return re.sub(r"\s+", " ", (title or "")).strip().lower()


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# 12.12: ContextVar, а не спільний dict — нічний «наздогін» іде окремою asyncio-задачею паралельно з tick;
# спільна змінна перезаписувалась чужим userId → повідомлення клієнтки вважалось менеджерським
# («manager replied first», агент не відповів на «Хочу Догляд!» о 07:30).
_UID = contextvars.ContextVar("price_agent_uid", default=None)


def is_mgr(m: dict) -> bool:
    """Повідомлення НЕ від клієнтки. Надійно — за sentBy != userId чату (повідомлення,
    надіслані через API агентом/автодотиском, приходять БЕЗ managerName)."""
    uid = _UID.get()
    if uid and m.get("sentBy"):
        return m.get("sentBy") != uid
    return bool((m.get("managerName") or "").strip())


def is_human_mgr(m: dict) -> bool:
    """Повідомлення живої менеджерки (з іменем), не агента."""
    return bool((m.get("managerName") or "").strip())


def bind_user(uid):
    _UID.set(uid)


def ad_message(msgs: list) -> Optional[dict]:
    for m in msgs:
        if not is_mgr(m) and (m.get("adInfo") or {}).get("adTitle"):
            return m
    return None


def client_questions(msgs: list, ad_msg: dict) -> list:
    """Тексти клієнтки після службового повідомлення з назвою реклами."""
    out = []
    own = (ad_msg.get("text") or "").strip()
    if own and ad_key(own) != ad_key(ad_msg["adInfo"]["adTitle"]):
        out.append(own)  # Instagram: питання клієнтки в тому ж повідомленні, що й мітка реклами
    for m in msgs:
        if is_mgr(m) or m is ad_msg or m["createdAt"] < ad_msg["createdAt"]:
            continue
        t = (m.get("text") or "").strip()
        if t and ad_key(t) != ad_key(ad_msg["adInfo"]["adTitle"]):
            out.append(t)
    return out


# ---------- картки: вчимося з відповідей менеджерок ----------

def extract_card(msgs: list) -> Optional[dict]:
    """З чату, де клієнтка спитала ціну, а менеджерка відповіла карткою, дістаємо картку:
    послідовність текстів/фото менеджерки до питання-закінчення. None — якщо це не картка."""
    ad = ad_message(msgs)
    if not ad:
        return None
    own = (ad.get("text") or "").strip()
    qs = [m for m in msgs if not is_mgr(m) and m["createdAt"] >= ad["createdAt"]
          and (m is not ad or (own and ad_key(own) != ad_key(ad["adInfo"]["adTitle"])))]
    first_q = next((m for m in qs if PRICE_Q.search(m.get("text") or "")), None)
    if not first_q:
        return None
    mg = [m for m in msgs if is_human_mgr(m) and m["createdAt"] > first_q["createdAt"]]
    if not mg:
        return None
    # перша відповідь менеджерки — послідовність до 3 хв від першого її повідомлення,
    # до першої репліки клієнтки
    t0 = _ts(mg[0]["createdAt"])
    nxt_client = next((m for m in msgs if not is_mgr(m) and m["createdAt"] > mg[0]["createdAt"]), None)
    if any(not is_human_mgr(m) and is_mgr(m) and m["createdAt"] < mg[0]["createdAt"] for m in msgs):
        return None  # чат, де першим відповів агент — не вчимося з нього
    seq = [m for m in mg if _ts(m["createdAt"]) - t0 <= timedelta(minutes=3)
           and (not nxt_client or m["createdAt"] < nxt_client["createdAt"])]
    items = []
    for m in seq:
        t = (m.get("text") or "").strip()
        url = (m.get("attachmentUrl") or "").strip()
        if url and not t:
            items.append({"img": url})
        elif t:
            if len(t) < 200 and t.rstrip().endswith(("?", "?)", "?🙂", "? 🙂", "?😊", "? 😊")) and not PRICE_IN_TEXT.search(t):
                continue  # питання-закінчення менеджерки — замінимо своїм
            if len(t) < 40 and re.match(r"^\s*(вітаю|добр)", t, re.I):
                continue  # коротке привітання — додаємо своє
            if len(t) < 300 and not PRICE_IN_TEXT.search(t):
                continue  # відповідь на інше питання клієнтки (вік, застосування) — не частина картки
            items.append({"text": t})
    if not any(PRICE_IN_TEXT.search(i.get("text", "")) for i in items):
        return None
    if sum(len(i.get("text", "")) for i in items) < 150 and not any("img" in i for i in items):
        return None  # лише «Ціна … грн» без опису/фото — замало для автовідповіді
    texts = [i["text"] for i in items if "text" in i]
    vols = {int(v) for t in texts for v, _ in ML.findall(t)}
    n_products = sum(1 for t in texts if PRICE_IN_TEXT.search(t) and len(t) > 150)
    if n_products >= 2 or "комбо" in ad_key(ad["adInfo"]["adTitle"]):
        kind = "combo"
    elif len(vols) >= 2:
        kind = "decant"
    else:
        kind = "single"
    return {"ad_title": ad["adInfo"]["adTitle"], "items": items, "kind": kind,
            "manager": seq[0].get("managerName"), "card_at": seq[0]["createdAt"]}


Q_SET = "Хочете, підкажу, чи підійде цей набір саме вашій шкірі? 🙂"
IS_SET = re.compile(r"набір|набор|\bset\b|k-set|\bkit\b", re.I)


def question_for(kind: str, title: str = "") -> str:
    if kind == "single" and IS_SET.search(title or ""):
        return Q_SET
    return {"combo": Q_COMBO, "decant": Q_DECANT}.get(kind, Q_SINGLE)


def build_reply(card: dict) -> list:
    """Список кроків для відправки: [{'text':..}|{'img':..}]."""
    first = (card["items"][0].get("text") or "") if card["items"] else ""
    steps = [] if re.match(r"^\s*вітаю", first, re.I) else [{"text": GREETING}]
    return steps + card["items"] + [{"text": question_for(card["kind"], card.get("ad_title", ""))}]


# ---------- Supabase (analytics) ----------

def _db():
    from src.database.supabase_client import get_client
    return get_client()


def load_cards() -> dict:
    try:
        rows = _db().table("price_agent_cards").select("*").execute().data or []
        return {r["ad_key"]: r for r in rows}
    except Exception as e:  # noqa: BLE001
        print(f"[price_agent] load_cards failed: {e}", flush=True)
        return {}


def save_card(card: dict, chat_id: str):
    row = {"ad_key": ad_key(card["ad_title"]), "ad_title": card["ad_title"], "items": card["items"],
           "kind": card["kind"], "source_chat": chat_id, "manager": card.get("manager"),
           "card_at": card["card_at"], "updated_at": datetime.now(pytz.utc).isoformat()}
    try:
        _db().table("price_agent_cards").upsert(row, on_conflict="ad_key").execute()
    except Exception as e:  # noqa: BLE001
        print(f"[price_agent] save_card failed: {e}", flush=True)
    return row


def log_row(row: dict):
    try:
        _db().table("price_agent_log").upsert(row, on_conflict="chat_id").execute()
    except Exception as e:  # noqa: BLE001
        print(f"[price_agent] log failed: {e}", flush=True)


def logged_ids(ids: list) -> set:
    if not ids:
        return set()
    try:
        res = _db().table("price_agent_log").select("chat_id").in_("chat_id", ids).execute()
        return {r["chat_id"] for r in (res.data or [])}
    except Exception:  # noqa: BLE001
        return set()


# ---------- копія переписки власнику (бот «Skin.One · Чернетки») ----------

def sitniks_link(cid: str) -> str:
    return f"https://web.sitniks.com/2341/chats/dialog/{cid}"


def _tg_token() -> Optional[str]:
    return os.getenv("SHADOW_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")


def _tg_chat() -> Optional[str]:
    return os.getenv("TELEGRAM_SHADOW_CHAT_ID") or os.getenv("TELEGRAM_LEADERSHIP_CHAT_ID")


async def _tg(method: str, **data):
    import httpx
    tok, chat = _tg_token(), _tg_chat()
    if not tok or not chat:
        return
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            await c.post(f"https://api.telegram.org/bot{tok}/{method}", data={"chat_id": chat, **data})
    except Exception as e:  # noqa: BLE001
        print(f"[price_agent] telegram {method} failed: {e}", flush=True)


async def notify_text(text: str):
    await _tg("sendMessage", text=text[:4000], disable_web_page_preview="true")


async def notify_sent(chat: dict, ad_title: str, question: str, steps: list, ad_at: str, t_start: datetime, img_err):
    """Повідомлення в «Чернетки» про відповідь агента. Рішення власника 04.12.2026: лише кому й о котрій
    (без копії самої відповіді); попередження — тільки якщо фото не дійшло."""
    t = datetime.now(KYIV).strftime("%H:%M")
    agent = "«Хочу Догляд!»" if question == "Хочу Догляд!" else "«Ціна?»"   # власник 11.12: видно, який агент відповів
    await notify_text(f"🤖 {agent} {t} · {SRC_NAME.get(chat.get('initialSource'), 'Facebook')} · {chat.get('userName') or '—'}\n"
                      f"🔗 {sitniks_link(chat['id'])}"
                      + (f"\n⚠️ фото не дійшло: {img_err[:120]}" if img_err else ""))


# ---------- передача менеджерці, коли клієнтка відповіла агенту ----------
# Правило власника (01.12.2026): чат лишається менеджерці, на яку Sitniks розподілив його
# спочатку; якщо вона НЕ на зміні — передаємо тій, хто на зміні й відповідала останньою.
# «На зміні» = відповідала клієнткам у Sitniks за останні ACTIVE_MIN хв.
# Автоматична зміна відповідальної через API ще не підтверджена (PUT /chats/{id}) —
# поки: статус «🔥 Гарячий лід від Агента» + повідомлення власнику в «Чернетки».
ACTIVE_MIN = 30
HANDOFF_STATUS = os.getenv("AGENT_HANDOFF_STATUS") or "🔥 Гарячий лід від Агента"
WORKING_STATUS = os.getenv("AGENT_WORKING_STATUS") or "🤖 В обробці Агентом"
WATCH_HOURS = 12


async def active_managers(sc) -> dict:
    """{менеджерка: час останньої відповіді} за останні ACTIVE_MIN хв (лише живі, з іменем)."""
    now = datetime.now(pytz.utc)
    r = await sc._get_with_retry(f"{sc.base_url}/chats", params={
        "firstMessageStartDate": (now - timedelta(days=2)).isoformat(),
        "firstMessageEndDate": now.isoformat(), "limit": 50})
    chats = sorted(r.get("data") or [], key=lambda c: c.get("lastMessageCreatedAt") or "", reverse=True)[:20]
    act: dict = {}
    for c in chats:
        if not c.get("lastMessageCreatedAt") or now - _ts(c["lastMessageCreatedAt"]) > timedelta(minutes=ACTIVE_MIN):
            continue
        for x in await sc.get_chat_messages(c["id"]):
            n = (x.get("managerName") or "").strip()
            if n and now - _ts(x["createdAt"]) <= timedelta(minutes=ACTIVE_MIN):
                t = _ts(x["createdAt"])
                if n not in act or t > act[n]:
                    act[n] = t
        await asyncio.sleep(0.15)
    return act


async def set_status(sc, cid: str, status: str, tries: int = 4) -> bool:
    """11.12: ~1 з 6 спроб Sitniks відхиляв разово (повтор вручну одразу спрацював) → до 4 спроб з паузою."""
    for i in range(tries):
        try:
            r = await sc.client.patch(f"{sc.base_url}/chats/{cid}/status", headers=sc.headers, json={"status": status})
            if r.status_code < 300:
                return True
            print(f"[price_agent] set_status {status} → {r.status_code} {r.text[:150]} (спроба {i + 1})", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[price_agent] set_status {status} error: {str(e)[:150]} (спроба {i + 1})", flush=True)
        await asyncio.sleep(3 * (i + 1))
    return False


async def watch_replies(sc):
    """Чати, де відповів агент: якщо клієнтка написала після агента — передаємо менеджерці."""
    since = (datetime.now(pytz.utc) - timedelta(hours=WATCH_HOURS)).isoformat()
    rows = _db().table("price_agent_log").select("*").eq("grp", "A").eq("sent_ok", True) \
        .is_("client_replied_at", "null").gte("sent_at", since).execute().data or []
    if not rows:
        return
    for r in rows:
        cid = r["chat_id"]
        chat = await sc.get_chat(cid)
        bind_user(chat.get("userId"))
        msgs = sorted(await sc.get_chat_messages(cid), key=lambda x: x["createdAt"])
        after = [x for x in msgs if not is_mgr(x) and _ts(x["createdAt"]) > _ts(r["sent_at"])]
        if not after:
            continue
        if any(is_human_mgr(x) and x["createdAt"] > after[0]["createdAt"] for x in msgs):
            # менеджерка вже підхопила — просто фіксуємо
            _db().table("price_agent_log").update({"client_replied_at": after[0]["createdAt"],
                                                   "handoff_note": "менеджерка вже відповіла"}).eq("chat_id", cid).execute()
            continue
        # Рішення власника 01.12.2026: чат НІКОМУ не передаємо — лишається менеджерці,
        # на яку Sitniks розподілив його спочатку. Лише статус + повідомлення власнику.
        assigned = (chat.get("assignedManagerName") or r.get("assigned_manager") or "").strip()
        target, note = (assigned or "—"), "лишається відповідальній"
        st_ok = await set_status(sc, cid, HANDOFF_STATUS)
        _db().table("price_agent_log").update({"client_replied_at": after[0]["createdAt"], "handoff_to": target,
                                               "handoff_note": note + ("" if st_ok else " (статус не встановлено)")}).eq("chat_id", cid).execute()
        await notify_text(f"🔥 Клієнтка відповіла агенту · {SRC_NAME.get(r.get('source') or 'facebook', '')}\n"
                          f"👤 {r.get('client_name') or '—'}: «{(after[0].get('text') or '[вкладення]')[:200]}»\n"
                          f"Чат у менеджерки: {target}\n🔗 {sitniks_link(cid)}")
        print(f"[price_agent] handoff {cid}: assigned={assigned} → {target} ({note})", flush=True)
        await asyncio.sleep(0.2)


# ---------- основний цикл ----------

class Agent:
    def __init__(self):
        self.cards = load_cards()
        self.done: set = set()      # chat_id, по яких рішення ухвалене
        self.stats = {"checked": 0, "price": 0}
        self.catchup_day = None     # дата (Київ), за яку нічний «наздогін» уже зроблено
        self.claimed: set = set()   # chat_id, які зараз обробляє фоновий нічний «наздогін»
        self.catchup_task = None

    async def learn(self, sc, chat_id: str, msgs: list):
        """Живе навчання вимкнене: картки оновлює seed_cards (найчастіша картка за 3 дні),
        щоб одна нетипова відповідь менеджерки не змінила картку."""
        return

    async def handle(self, sc, chat: dict, now: datetime, m: str, catchup: bool = False):
        cid = chat["id"]
        bind_user(chat.get("userId"))
        msgs = sorted([x for x in await sc.get_chat_messages(cid) if (x.get("messageScope") or "standard") == "standard"],
                      key=lambda x: x["createdAt"])
        ad = ad_message(msgs)
        if any(is_mgr(x) for x in msgs):
            if ad:
                await self.learn(sc, cid, msgs)   # менеджерка вже відповіла — вчимося з її картки
            self.done.add(cid)
            return
        if not ad:
            # без реклами (кнопка в профілі Instagram) — лише «Хочу Догляд!»
            cl = [x for x in msgs if not is_mgr(x)]
            texts = [(x.get("text") or "").strip() for x in cl]
            st = dg_state(texts)
            if st == "dg" and dg_mode() != "off":
                if now - _ts(cl[-1]["createdAt"]) >= timedelta(seconds=WAIT_DG_SEC):
                    await self.handle_dg(sc, chat, now, None, cl[0]["createdAt"])
                elif not catchup:
                    return   # ще чекаємо — клієнтка може дописати
            self.done.add(cid)   # не з реклами й не «Хочу Догляд!» — не наша справа
            return
        qs = client_questions(msgs, ad)
        price_q = next((q for q in qs if PRICE_Q.search(q)), None)
        if not price_q and dg_mode() != "off":
            title = ad["adInfo"]["adTitle"]
            st = dg_state([q for q in qs if not is_ad_echo(q, title)])
            if st == "dg":
                last = max(x["createdAt"] for x in msgs if not is_mgr(x))
                if catchup or now - _ts(last) >= timedelta(seconds=WAIT_DG_SEC):
                    await self.handle_dg(sc, chat, now, ad, ad["createdAt"])
                    self.done.add(cid)
                return   # ще чекаємо: може дописати питання про ціну
        if not price_q:
            if qs and now - _ts(ad["createdAt"]) > timedelta(minutes=WAIT_QUESTION_MIN):
                self.done.add(cid)  # написала щось інше («Хочу Догляд!» тощо) — менеджерці
            elif catchup or now - _ts(ad["createdAt"]) > timedelta(minutes=NEW_CHAT_WINDOW_MIN):
                self.done.add(cid)
            return
        self.done.add(cid)
        self.stats["price"] += 1
        title = ad["adInfo"]["adTitle"]
        card = self.cards.get(ad_key(title))
        g = group_of(cid)
        row = {"chat_id": cid, "mode": m, "grp": g, "ad_title": title, "source": chat.get("initialSource"), "client_name": chat.get("userName"),
               "assigned_manager": chat.get("assignedManagerName"),
               "client_text": price_q[:500], "card_found": bool(card), "reply": None,
               "ad_at": ad["createdAt"], "detected_at": now.isoformat(), "sent_at": None, "sent_ok": None, "error": None}
        if g == "A" and card:
            steps = build_reply(card)
            row["reply"] = steps
            if m == "live":
                try:
                    # остання перевірка: менеджерка могла відповісти, поки ми готувались
                    fresh = await sc.get_chat_messages(cid)
                    if any(is_mgr(x) for x in fresh):
                        row.update(sent_ok=False, error="manager replied first")
                    else:
                        t_start = datetime.now(pytz.utc)
                        img_err = None
                        for s in steps:
                            if "img" in s:
                                try:
                                    await sc.send_message(cid, "", attachments=[s["img"]])
                                except Exception as e:  # noqa: BLE001 — фото не пройшло: текст усе одно шлемо
                                    img_err = str(e)[:200]
                            else:
                                await sc.send_message(cid, s["text"])
                            await asyncio.sleep(1.2)
                        st_ok = await set_status(sc, cid, WORKING_STATUS)
                        row.update(sent_at=datetime.now(pytz.utc).isoformat(), sent_ok=True,
                                   error="; ".join(x for x in [("img: " + img_err) if img_err else "",
                                                               "" if st_ok else "status not set"] if x) or None)
                        await notify_sent(chat, title, price_q, steps, ad["createdAt"], t_start, img_err)
                except Exception as e:  # noqa: BLE001
                    row.update(sent_ok=False, error=str(e)[:300])
                    await notify_text(f"⚠️ Агент «Ціна?»: не вдалося відповісти {chat.get('userName') or '—'} — {str(e)[:150]}\n{sitniks_link(cid)}")
        log_row(row)
        print(f"[price_agent] {m} grp={g} card={'yes' if card else 'NO'} sent={row['sent_ok']} {chat.get('userName')}: {price_q[:60]}", flush=True)

    async def _send(self, sc, cid: str, steps: list) -> tuple:
        """Надсилає кроки; → (img_err | None). Виняток — якщо текст не пішов."""
        img_err = None
        for s in steps:
            if "img" in s:
                try:
                    await sc.send_message(cid, "", attachments=[s["img"]])
                except Exception as e:  # noqa: BLE001 — фото не пройшло: текст усе одно шлемо
                    img_err = str(e)[:200]
            else:
                await sc.send_message(cid, s["text"])
            await asyncio.sleep(1.2)
        return img_err

    async def handle_dg(self, sc, chat: dict, now: datetime, ad: Optional[dict], ad_at: str):
        """«Хочу Догляд!»: одна відповідь (питання «що турбує?»), далі — менеджерка."""
        cid = chat["id"]
        m = dg_mode()
        self.done.add(cid)
        self.stats["dg"] = self.stats.get("dg", 0) + 1
        title = ad["adInfo"]["adTitle"] if ad else None
        card = self.cards.get(ad_key(title)) if title else None
        assigned = dg_variant(cid)
        steps, variant = dg_reply(assigned, card)
        if not title:
            variant = "question_noad"
        row = {"chat_id": cid, "mode": m, "grp": "A", "trigger": "dg", "variant": variant, "ad_title": title,
               "source": chat.get("initialSource"), "client_name": chat.get("userName"),
               "assigned_manager": chat.get("assignedManagerName"), "client_text": "Хочу Догляд!",
               "card_found": bool(card), "reply": steps, "ad_at": ad_at, "detected_at": now.isoformat(),
               "sent_at": None, "sent_ok": None, "error": None}
        if m == "live":
            try:
                fresh = await sc.get_chat_messages(cid)
                if any(is_mgr(x) for x in fresh):
                    row.update(sent_ok=False, error="manager replied first")
                else:
                    t_start = datetime.now(pytz.utc)
                    img_err = await self._send(sc, cid, steps)
                    st_ok = await set_status(sc, cid, WORKING_STATUS)
                    row.update(sent_at=datetime.now(pytz.utc).isoformat(), sent_ok=True,
                               error="; ".join(x for x in [("img: " + img_err) if img_err else "",
                                                           "" if st_ok else "status not set"] if x) or None)
                    await notify_sent(chat, title or "", "Хочу Догляд!", steps, ad_at, t_start, img_err)
            except Exception as e:  # noqa: BLE001
                row.update(sent_ok=False, error=str(e)[:300])
                await notify_text(f"⚠️ Агент «Хочу Догляд!»: не вдалося відповісти {chat.get('userName') or '—'} — {str(e)[:150]}\n{sitniks_link(cid)}")
        log_row(row)
        print(f"[dg_agent] {m} variant={variant} sent={row['sent_ok']} {chat.get('userName')} ad={(title or '—')[:40]}", flush=True)

    async def tick(self, sc, m: str):
        now = datetime.now(pytz.utc)
        local = now.astimezone(KYIV)
        # Рішення власника 03.12.2026: перший прохід дня (07:30) обробляє всі нові чати з реклами,
        # що прийшли після вечірньої зупинки (23:00 попереднього дня; беремо з 22:40 — з запасом
        # на 20-хв вікно). Наздоганяємо лише до 09:00, щоб рестарт удень не відповідав на старі чати.
        catchup = self.catchup_day != local.date() and (local.hour, local.minute) < CATCHUP_UNTIL
        if catchup:
            stop = KYIV.localize(datetime.combine(local.date() - timedelta(days=1),
                                                  datetime.min.time()).replace(hour=HOURS[1][0], minute=HOURS[1][1]))
            start = stop.astimezone(pytz.utc) - timedelta(minutes=NEW_CHAT_WINDOW_MIN)
        else:
            start = now - timedelta(minutes=NEW_CHAT_WINDOW_MIN)
        chats = []
        for src in sources():
            skip = 0
            while True:
                r = await sc._get_with_retry(f"{sc.base_url}/chats", params={
                    "initialSource": src,
                    "firstMessageStartDate": start.isoformat(),
                    "firstMessageEndDate": (now + timedelta(minutes=1)).isoformat(),
                    "limit": 50, "skip": skip})
                d = r.get("data") or []
                chats += [c for c in d if c["id"] not in self.done]
                if not catchup or len(d) < 50:
                    break
                skip += 50
        if not chats:
            if catchup:
                self.catchup_day = local.date()
            return
        known = logged_ids([c["id"] for c in chats])
        self.done |= known
        chats = [c for c in chats if c["id"] not in known and c["id"] not in self.claimed]
        if catchup:
            # 04.12: нічна черга йде ФОНОМ, щоб паузи 20–60 с між нічними відповідями не блокували нові чати
            self.catchup_day = local.date()
            print(f"[price_agent] catch-up since {start.astimezone(KYIV):%d.%m %H:%M}: {len(chats)} chats", flush=True)
            self.claimed |= {c["id"] for c in chats}
            self.catchup_task = asyncio.create_task(self._catchup(sc, chats, now, m))
            return
        for c in chats:
            self.stats["checked"] += 1
            try:
                await self.handle(sc, c, now, m)
            except Exception as e:  # noqa: BLE001
                print(f"[price_agent] handle {c['id']} failed: {e}", flush=True)
            await asyncio.sleep(0.2)
        if len(self.done) > 20000:
            self.done = set(list(self.done)[-5000:])


    async def _catchup(self, sc, chats: list, now: datetime, m: str):
        sent = 0
        try:
            for c in chats:
                if c["id"] in self.done:
                    continue
                self.stats["checked"] += 1
                before = self.stats["price"] + self.stats.get("dg", 0)
                try:
                    await self.handle(sc, c, now, m, catchup=True)
                except Exception as e:  # noqa: BLE001
                    print(f"[price_agent] catch-up handle {c['id']} failed: {e}", flush=True)
                finally:
                    self.claimed.discard(c["id"])
                if self.stats["price"] + self.stats.get("dg", 0) > before and (m == "live" or dg_mode() == "live"):
                    sent += 1
                    from src.followup.pacing import human_pause
                    await human_pause()  # нічні відповіді — не пачкою, а з паузою 20–60 с
                await asyncio.sleep(0.5)
        finally:
            self.claimed.clear()
            print(f"[price_agent] catch-up done: {len(chats)} chats, answered {sent}", flush=True)


# 21.12: з одного чату до реклами сироватки Medik8 «прилипла» картка крему — 9 клієнток отримали не той засіб.
# Тепер картку зберігаємо, лише якщо вона не суперечить назві реклами.
_MATCH_PROMPT = (
    "Магазин косметики. Дано назву реклами в Instagram/Facebook і картку, яку надсилають клієнткам, що спитали ціну з цієї реклами. "
    "Чи про ТОЙ САМИЙ засіб (або набір/догляд) картка? "
    "match=false — у назві реклами названо конкретний засіб, бренд або лінійку, а картка явно про інший засіб. "
    "match=true — засіб збігається, або картка є одним із засобів набору чи комбо з назви, або назва загальна "
    "(комбо, підбір догляду, проблема шкіри) і картка їй не суперечить. Мова, регістр, дати й службові слова "
    "(широка, залученість, дубль, лімітований) не важливі. «Омолоджувальне комбо» = креми USOLAB Bio Renaturation Repair для обличчя та очей. "
    'Поверни тільки JSON {"match": true|false, "card": "<засіб у картці, 2–6 слів>"}.')


async def card_matches(title: str, items: list) -> tuple:
    """→ (True | False | None, назва засобу в картці). None — перевірити не вдалося (тоді поводимось, як раніше)."""
    from src.followup.silent_mid import _ask_json
    body = "\n---\n".join(i["text"][:900] for i in items if i.get("text"))
    try:
        res = await _ask_json(_MATCH_PROMPT, f"РЕКЛАМА: {title}\n\nКАРТКА:\n{body}") or {}
        ok = res.get("match")
        return (ok if isinstance(ok, bool) else None), str(res.get("card") or "")[:80]
    except Exception as e:  # noqa: BLE001
        print(f"[price_agent] card check failed: {e}", flush=True)
        return None, ""


async def pick_card(lst: list) -> tuple:
    """[(картка, chat_id)] однієї реклами → ((картка, chat_id, скільки разів) | None, [відхилені засоби]).
    Найчастіша картка, що відповідає рекламі; не підходить — беремо наступну за частотою."""
    from collections import Counter
    sig = lambda cd: tuple((i.get("text") or i.get("img") or "").strip() for i in cd["items"])
    rejected = []
    for s_, n in Counter(sig(cd) for cd, _ in lst).most_common():
        cd, cid = max(((cd, cid) for cd, cid in lst if sig(cd) == s_), key=lambda x: x[0]["card_at"])
        if "комбо" in ad_key(cd["ad_title"]):      # 21.12: до комбо «прилипла» картка лише з кремом для очей
            from src.followup.price_silent import price_cards
            if len(price_cards([i.get("text") or "" for i in cd["items"]])) < 2:
                rejected.append(("лише один засіб із комбо", cid))
                continue
        ok, what = await card_matches(cd["ad_title"], cd["items"])
        if ok is False:
            rejected.append((what or "інший засіб", cid))
            continue
        cd["kind"] = Counter(x["kind"] for x, _ in lst if sig(x) == s_).most_common(1)[0][0]
        return (cd, cid, n), rejected
    return None, rejected


def rejected_text(bad: list) -> str:
    lines = ["⚠️ Агент «Ціна?»: картка не відповідає рекламі, не зберіг"]
    for title, rejected, has_other in bad:
        for what, cid in rejected:
            lines.append(f"\n• Реклама: {title}\n  У чаті надіслали: {what}\n  🔗 {sitniks_link(cid)}")
        lines.append("  Взяв іншу картку, яка підходить." if has_other else "  Нову картку не взяв.")
    return "\n".join(lines)


async def seed_cards(days: int = 3, save: bool = True):
    """Щодня 07:30 (і при старті, якщо карток немає): для кожної реклами — НАЙЧАСТІША картка,
    якою менеджерки відповідали на питання про ціну за останні days днів."""
    from collections import Counter, defaultdict
    from src.sitniks.client import SitniksClient
    sc = SitniksClient()
    found = defaultdict(list)
    n = 0
    try:
        now = datetime.now(pytz.utc)
        chats = []
        for src in sources():
            skip = 0
            while True:
                r = await sc._get_with_retry(f"{sc.base_url}/chats", params={
                    "initialSource": src, "firstMessageStartDate": (now - timedelta(days=days)).isoformat(),
                    "firstMessageEndDate": now.isoformat(), "limit": 50, "skip": skip})
                d = r.get("data") or []
                chats += d
                if len(d) < 50:
                    break
                skip += 50
        for c in chats:
            msgs = sorted(await sc.get_chat_messages(c["id"]), key=lambda x: x["createdAt"])
            bind_user(c.get("userId"))
            card = extract_card(msgs)
            if card:
                found[ad_key(card["ad_title"])].append((card, c["id"]))
            n += 1
            await asyncio.sleep(0.15)
    finally:
        await sc.close()
    cards, bad = {}, []
    for k, lst in found.items():
        best, rejected = await pick_card(lst)
        if rejected:
            print(f"[price_agent] card rejected: {lst[0][0]['ad_title'][:60]} → {[w for w, _ in rejected]}", flush=True)
            bad.append((lst[0][0]["ad_title"], rejected, bool(best)))
        if not best:
            continue            # у базі лишається попередня картка (якщо була); немає — відповідають менеджерки
        cd, cid, best_n = best
        cd["support"] = f"{best_n}/{len(lst)}"
        cards[k] = save_card(cd, cid) if save else cd
        print(f"[price_agent] card: {cd['ad_title'][:60]} kind={cd['kind']} support={best_n}/{len(lst)}", flush=True)
    print(f"[price_agent] seed_cards: scanned {n} chats, cards={len(cards)}", flush=True)
    if bad and save:
        await notify_text(rejected_text(bad))
    return cards


async def run_loop():
    """Фонова задача в main.py: опитування кожні POLL_SEC з 07:30 до 23:00 Київ."""
    from src.sitniks.client import SitniksClient
    m = mode()
    if m == "off":
        print("[price_agent] off", flush=True)
        return
    ag = Agent()
    if not ag.cards:
        await seed_cards()
        ag.cards = load_cards()
    else:
        # оновлюємо картки у фоні при кожному старті (нові джерела/реклами одразу після деплою)
        asyncio.create_task(refresh_cards_job(delay=15 * 60))  # 04.12: не в один момент із нічною чергою
    print(f"[price_agent] started mode={m}, cards={len(ag.cards)}", flush=True)
    sc = SitniksClient()
    if m == "live":
        try:  # чатам, де агент уже відповів, а клієнтка мовчить — статус «В обробці Агентом»
            since = (datetime.now(pytz.utc) - timedelta(hours=WATCH_HOURS)).isoformat()
            for r in (_db().table("price_agent_log").select("chat_id").eq("sent_ok", True)
                      .is_("client_replied_at", "null").gte("sent_at", since).execute().data or []):
                ch = await sc.get_chat(r["chat_id"])
                if (ch.get("status") or "") in ("Новый", "Новий", "Новій", "New"):
                    ok = await set_status(sc, r["chat_id"], WORKING_STATUS)
                    print(f"[price_agent] backfill status {r['chat_id']}: {ok}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[price_agent] backfill failed: {e}", flush=True)
    n_tick = 0
    try:
        while True:
            global _RELOAD
            if _RELOAD:
                ag.cards = load_cards()
                _RELOAD = False
            t = datetime.now(KYIV)
            if HOURS[0] <= (t.hour, t.minute) < HOURS[1]:
                try:
                    await ag.tick(sc, m)
                except Exception as e:  # noqa: BLE001
                    print(f"[price_agent] tick failed: {e}", flush=True)
                    await asyncio.sleep(20)
                n_tick += 1
                if (m == "live" or dg_mode() == "live") and n_tick % 6 == 0:
                    try:
                        await watch_replies(sc)
                    except Exception as e:  # noqa: BLE001
                        print(f"[price_agent] watch failed: {e}", flush=True)
            await asyncio.sleep(POLL_SEC)
    finally:
        await sc.close()


# ---------- звіт власнику ----------

async def report_job():
    """Тіньовий/бойовий звіт: агентські чати за сьогодні — що агент надіслав би (або надіслав)
    і що реально відповіла менеджерка та як швидко."""
    from src.sitniks.client import SitniksClient
    from src.config import settings
    from src.telegram_bot.bot import bot
    m = mode()
    if m == "off":
        return
    day0 = datetime.now(KYIV).replace(hour=0, minute=0, second=0, microsecond=0)
    all_rows = _db().table("price_agent_log").select("*").gte("detected_at", day0.astimezone(pytz.utc).isoformat()) \
        .order("detected_at").execute().data or []
    rows = [r for r in all_rows if (r.get("trigger") or "price") == "price"]
    dg_rows = [r for r in all_rows if r.get("trigger") == "dg"]
    if not rows and not dg_rows:
        return
    sc = SitniksClient()
    lines = []
    try:
        if dg_rows:
            lines.append(await dg_report_lines(sc, dg_rows))
        A = [r for r in rows if r["grp"] == "A"]
        B = [r for r in rows if r["grp"] == "B"]
        nocard = [r for r in rows if not r["card_found"]]
        srcs = " + ".join(SRC_NAME[x] for x in sources())
        head = (f"🟢 Агент «Ціна?» ({srcs})" if m == "live" else f"👻 Агент «Ціна?» {srcs} — тіньовий режим (нічого НЕ надіслано)")
        lines.append(f"{head} · {datetime.now(KYIV):%d.%m %H:%M}\nПитань про ціну сьогодні: {len(rows)} · агент A: {len(A)} · контроль B: {len(B)} · без картки: {len(nocard)}")
        delays = []
        for r in A[-12:]:
            msgs = sorted(await sc.get_chat_messages(r["chat_id"]), key=lambda x: x["createdAt"])
            mg = [x for x in msgs if is_human_mgr(x) and x["createdAt"] > r["detected_at"][:19]]
            if mg:
                d = (_ts(mg[0]["createdAt"]) - _ts(r["ad_at"])).total_seconds() / 60
                delays.append(d)
                real = next(((x.get("text") or "")[:70] for x in mg if len((x.get("text") or "")) > 20), "[картка/фото]")
                mline = f"менеджерка через {d:.0f} хв: «{real}…»"
            else:
                mline = "менеджерка ще не відповіла"
            if r["reply"]:
                q = r["reply"][-1].get("text", "")
                n_img = sum(1 for s in r["reply"] if "img" in s)
                verb = "надіслав" if r.get("sent_ok") else ("помилка: " + (r.get("error") or "") if r.get("sent_ok") is False else "надіслав би")
                lines.append(f"\n• {r['client_name'] or '—'}: «{r['client_text'][:50]}»\n  агент {verb}: картка ({len(r['reply']) - 2} повід., фото {n_img}) + «{q}»\n  {mline}")
            else:
                lines.append(f"\n• {r['client_name'] or '—'}: «{r['client_text'][:50]}» — картки для реклами немає\n  {mline}")
            await asyncio.sleep(0.2)
        if delays:
            delays.sort()
            lines.append(f"\nМенеджерки на ці питання відповідали за медіану {delays[len(delays)//2]:.0f} хв (агент — ~10–20 с).")
        if nocard:
            lines.append("\nНемає картки для реклами: " + "; ".join(sorted({(r['ad_title'] or '')[:45] for r in nocard})))
    finally:
        await sc.close()
    chat = settings.TELEGRAM_SHADOW_CHAT_ID or settings.TELEGRAM_LEADERSHIP_CHAT_ID
    text = "\n".join(lines)
    for i in range(0, len(text), 3900):
        await bot.send_message(chat, text[i:i + 3900])


async def dg_report_lines(sc, rows: list) -> str:
    """Розділ звіту «Хочу Догляд!»: що агент надіслав (би) і що зробила клієнтка/менеджерка."""
    dm = dg_mode()
    head = "🟢 Агент «Хочу Догляд!»" if dm == "live" else "👻 Агент «Хочу Догляд!» — тіньовий режим (нічого НЕ надіслано)"
    from collections import Counter
    cnt = Counter(r.get("variant") for r in rows)
    out = [f"{head}\nЗвернень сьогодні: {len(rows)} · з реклами: {cnt.get('question', 0) + cnt.get('card', 0) + cnt.get('question_nocard', 0)}"
           f" · без реклами: {cnt.get('question_noad', 0)}"]
    for r in rows[-12:]:
        msgs = sorted(await sc.get_chat_messages(r["chat_id"]), key=lambda x: x["createdAt"])
        mg = [x for x in msgs if is_human_mgr(x) and x["createdAt"] > r["detected_at"][:19]]
        mline = "менеджерка ще не відповіла"
        if mg:
            d = (_ts(mg[0]["createdAt"]) - _ts(r["ad_at"])).total_seconds() / 60
            real = next(((x.get("text") or "")[:60] for x in mg if len(x.get("text") or "") > 15), "[картка/фото]")
            mline = f"менеджерка через {d:.0f} хв: «{real}…»"
        what = {"card": "картка + «" + ((r["reply"] or [{}])[-1].get("text") or "")[:45] + "»",
                "question": "питання «що турбує?»", "question_nocard": "питання (картки для реклами немає)",
                "question_noad": "питання (без реклами)"}.get(r.get("variant"), r.get("variant"))
        verb = "надіслав" if r.get("sent_ok") else ("помилка" if r.get("sent_ok") is False else "надіслав би")
        out.append(f"\n• {r['client_name'] or '—'} · {(r.get('ad_title') or 'без реклами')[:35]}\n  агент {verb}: {what}\n  {mline}")
        await asyncio.sleep(0.2)
    return "\n".join(out) + "\n"


async def refresh_cards_job(delay: float = 0):
    """Щоденне оновлення карток (07:00, до старту агента — 04.12: о 07:30 воно конкурувало з нічною
    чергою за ліміт запитів Sitniks і агент зависав) — живий цикл підхопить їх через reload."""
    if delay:
        await asyncio.sleep(delay)
    try:
        await seed_cards()
        global _RELOAD
        _RELOAD = True
    except Exception as e:  # noqa: BLE001
        print(f"[price_agent] refresh_cards failed: {e}", flush=True)

_RELOAD = False
