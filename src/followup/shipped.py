"""«Ваше замовлення відправлено ✅ + ТТН» — автоматично, коли Нова Пошта реально забрала посилку.

Погоджено з власником 07.12.2026:
- тригер — НП-статус «в дорозі» / «у місті одержувача» / «прибув у відділення» (посилку передали),
  а не створення ТТН і не статус Sitniks «Відправлено» (ним майже не користуються);
- текст — шаблон менеджерок + номер ТТН; вітання за часом доби;
- перевірка кожні 30 хв 09:00–21:00 (пізніші — наступного ранку);
- не пишемо, якщо менеджерка вже написала «замовлення відправлено» по цьому замовленню (на старті частину
  менеджерки ще шлють вручну), співробітницям, скасованим; вікно Instagram/FB закрите — пропуск;
- замовлення без чату — той самий пошук Viber/Telegram, що й у «Як вам догляд?»;
- кілька замовлень одній клієнтці за прохід — одне повідомлення з усіма ТТН;
- паузи 20–60 с між клієнтками; звіт кожного проходу — у «Чернетки».

Режими (env SHIPPED_MODE): off | shadow (за замовчуванням — нічого не надсилає, лише звіт) | live.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, time, timedelta
from typing import Optional

import pytz

from src.followup.after_delivery import (CANCEL_WORDS, KYIV, STAFF, WINDOW_H, WINDOW_SOURCES, _is_client, _ts,
                                         find_chat, load_private_chats, notify_text)

SENT_CODES = {"4", "41", "5", "6", "101"}   # здали у відділення / в дорозі (власник 07.12: від «У місті відправника»)
ARRIVED_CODES = {"7", "8"}               # уже у відділенні одержувача — «відправлено» писати пізно
WORK = (time(9, 0), time(21, 0))
LOOKBACK_DAYS = 6
TTN_MAX_AGE_DAYS = 3   # ТТН, створені давніше, не беремо (старі посилки на старті)
MAX_SENDS_PER_RUN = 60
ALREADY = re.compile(r"замовлення\s+(вже\s+)?відправлен|відправили\s+(ваше\s+|вам\s+)?(замовлення|посилку)"
                     r"|посилк\w*\s+(вже\s+)?відправлен", re.I)


def mode() -> str:
    m = (os.getenv("SHIPPED_MODE") or "shadow").strip().lower()
    return m if m in ("off", "shadow", "live") else "shadow"


def build_text(ttns: list, now: datetime) -> str:
    h = now.astimezone(KYIV).hour
    hello = "Доброго вечора" if h >= 18 else "Доброго дня"
    bye = "Гарного вечора" if h >= 16 else "Гарного дня"
    nums = f"Номер ТТН: {ttns[0]}" if len(ttns) == 1 else "Номери ТТН: " + ", ".join(ttns)
    return f"{hello} 🤗\nВаше замовлення відправлено✅\n{nums}\nОчікуйте😊 {bye} ❤️"


# ---------- журнал ----------

def _db():
    from src.database.supabase_client import get_client
    return get_client()


def logged_orders(ids: list) -> set:
    out = set()
    for i in range(0, len(ids), 200):
        res = _db().table("shipped_log").select("order_id").in_("order_id", ids[i:i + 200]).execute()
        out |= {r["order_id"] for r in (res.data or [])}
    return out


def log_row(row: dict):
    _db().table("shipped_log").upsert(row, on_conflict="order_id").execute()


async def np_statuses(docs: list) -> dict:
    """docs: [(ttn, phone)] → {ttn: status_code}."""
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
                out[str(d.get("Number"))] = str(d.get("StatusCode"))
    finally:
        await np.client.aclose()
    return out


# ---------- основний прохід ----------

async def run(now: Optional[datetime] = None, notify: bool = True, dry: bool = False,
              max_sends: int = MAX_SENDS_PER_RUN) -> dict:
    from src.sitniks.client import SitniksClient

    m = mode()
    now = now or datetime.now(pytz.utc)
    stats = {"mode": m, "orders": 0, "shipped": 0, "reasons": {}, "send": [], "skip": [], "errors": []}
    if m == "off":
        return stats
    t = now.astimezone(KYIV).time()
    if not (WORK[0] <= t <= WORK[1]):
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
            if str(d.get("trackingStatusId") or "") in ("9", "10", "11", "2", "3", "7", "8"):
                continue   # уже у відділенні / отримано / видалено — пізно
            if (_ts(d.get("createdAt")) or now) < now - timedelta(days=TTN_MAX_AGE_DAYS):
                continue
            cand.append(o)
        done = logged_orders([str(o["id"]) for o in cand])
        cand = [o for o in cand if str(o["id"]) not in done]
        np = await np_statuses([(o["delivery"]["billOfLading"], (o.get("client") or {}).get("phone")) for o in cand])
        idx = None
        groups: dict = {}   # chat_id → {"orders": [...], "base": ...}
        for o in cand:
            ttn = o["delivery"]["billOfLading"]
            code = np.get(ttn) or str(o["delivery"].get("trackingStatusId") or "")
            if code not in SENT_CODES:
                continue
            stats["shipped"] += 1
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
                "chat_match": match, "mode": m, "client_name": (o.get("client") or {}).get("fullname"),
                "manager": ((o.get("responsible") or {}).get("user") or {}).get("fullname"),
                "ttn": ttn, "np_status": code,
            }
            if not cid:
                if match.startswith("пошук чату"):
                    stats["errors"].append(f"№{base['order_number']}: {match}")
                else:
                    _final(stats, base, match, dry)
                continue
            groups.setdefault(cid, []).append((o, base))

        sent = 0
        for cid, items in groups.items():
            try:
                chat = await sc.get_chat(cid)
                chat = chat.get("data", chat) if isinstance(chat, dict) else {}
                msgs = await sc.get_chat_messages(cid)
            except Exception as e:  # noqa: BLE001 — наступний прохід
                stats["errors"].append(f"№{items[0][1]['order_number']}: чат не прочитався ({type(e).__name__})")
                continue
            source = chat.get("initialSource") or chat.get("source")
            uid = chat.get("userId")
            msgs = [x for x in msgs if (x.get("messageScope") or "standard") == "standard" and x.get("createdAt")]
            todo = []
            for o, base in items:
                base["source"] = source
                created = _ts(o.get("createdAt")) or (now - timedelta(days=LOOKBACK_DAYS))
                if any(_ts(x["createdAt"]) > created and ALREADY.search(x.get("text") or "") for x in msgs):
                    _final(stats, base, "менеджерка вже написала", dry)
                    continue
                todo.append((o, base))
            if not todo:
                continue
            if source in WINDOW_SOURCES:
                cl = [x for x in msgs if _is_client(x, uid)]
                last = max((_ts(x["createdAt"]) for x in cl), default=None)
                if not last or now > last + timedelta(hours=WINDOW_H) - timedelta(minutes=60):
                    for o, base in todo:
                        _final(stats, base, "вікно Instagram закрите", dry)
                    continue
            ttns = [b["ttn"] for _, b in todo]
            text = build_text(ttns, now)
            row_kw = {"decision": "send", "reason": "посилку передано НП", "message": text}
            ok, err = None, None
            if m == "live" and not dry and sent < max_sends:
                try:
                    if sent:
                        from src.followup.pacing import human_pause
                        await human_pause()   # правило власника: по одній, 20–60 с
                    await sc.send_message(cid, text)
                    ok = True
                    sent += 1
                except Exception as e:  # noqa: BLE001
                    ok, err = False, str(e)[:300]
                    stats["errors"].append(f"№{todo[0][1]['order_number']}: {err[:150]}")
            for o, base in todo:
                row = {**base, **row_kw}
                if ok is not None:
                    row.update(sent_ok=ok, error=err, sent_at=datetime.now(pytz.utc).isoformat() if ok else None)
                if ok is False:
                    continue   # не логуємо — спробуємо ще раз наступним проходом
                if not dry:
                    log_row(row)
                stats["send"].append(row)
    finally:
        await sc.close()
    if notify and not dry and (stats["send"] or stats["errors"]):
        await notify_text(report_text(stats, now))
    return stats


def _final(stats: dict, base: dict, reason: str, dry: bool):
    row = {**base, "decision": "skip", "reason": reason}
    stats["skip"].append(row)
    stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1
    if not dry:
        log_row(row)


def report_text(stats: dict, now: datetime) -> str:
    from src.price_agent.agent import sitniks_link
    t = now.astimezone(KYIV).strftime("%d.%m %H:%M")
    head = "📦 «Відправлено + ТТН»" if stats["mode"] == "live" else "👻 «Відправлено + ТТН» (тіньовий режим — нічого НЕ надіслано)"
    lines = [f"{head} · {t}", f"Повідомлень: {len(stats['send'])} · пропущено: {len(stats['skip'])} {stats['reasons'] or ''}"]
    for r in stats["send"]:
        verb = "✅" if r.get("sent_ok") else "надіслав би"
        lines.append(f"• {verb} {r['client_name'] or '—'} · №{r['order_number']} · ТТН {r['ttn']} · {sitniks_link(r['chat_id'])}")
    if stats["errors"]:
        lines.append("⚠️ " + "; ".join(stats["errors"][:5]))
    return "\n".join(lines)


async def shipped_job():
    try:
        res = await run()
        if res["shipped"] or res["errors"]:
            print(f"[shipped] {res['mode']} shipped={res['shipped']} send={len(res['send'])} "
                  f"skip={len(res['skip'])} reasons={res['reasons']} errors={len(res['errors'])}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[shipped] FAILED: {e}", flush=True)
