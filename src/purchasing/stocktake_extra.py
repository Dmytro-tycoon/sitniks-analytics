"""Інвентаризація: зібрані посилки й товар, що щойно приїхав (30.12.2026).

Перша звірка (29.12) показала дві причини розбіжностей:
  1. «✅зібрано» в коментарі — товар уже в посилці, на полиці його немає, а списується він лише за датою ТТН.
     Тож до порахованого додаємо зібране, що ще спишеться: без ТТН або з ТТН після дати залишку.
  2. Дата надходження в таблиці — оцінка (рахунок + 2 дні). Приїхало раніше й пораховане → додалося б удруге;
     дата вже минула, а посилки ще немає → не додалося б зовсім.
Бот лише припускає, людина підтверджує кнопками.
"""
import re
from datetime import datetime, timedelta

from src.purchasing.gifts import order_gifts
from src.purchasing.stock_auto import (CANCEL, COLLECTED, FIRST, KYIV, LAST, LOOKBACK_DAYS, RECEIPTS,
                                       SPREADSHEET_ID, TOP, ItemMap, in_box, iso_dt, np_dates)

EVENT = "зібрані"           # подія журналу: скільки додано до порахованого
RECENT_DAYS = 3             # надходження, дата яких щойно минула, теж перепитуємо
EXCEPT = re.compile(r"зібран\w*\s*,?\s*(?:крім|окрім|без)\s+([^❗✅🎁(\n]+)", re.I)
STEMS = {"спф": "spf", "очі": "оч", "очей": "оч"}


def _stems(text):
    words = re.findall(r"[a-zа-яіїєґ']+", (text or "").lower().replace("’", "'"))
    return {STEMS.get(w, w[:4]) for w in words if len(w) > 2 or w in ("вв", "bb")}


def missing_lines(comment, titles):
    """«зібрано крім під очі» → індекси рядків замовлення, яких, імовірно, ще немає в посилці."""
    m = EXCEPT.search(comment or "")
    if not m:
        return set()
    want = _stems(m.group(1))
    names = [re.sub(r"spf", "spf ", (t or "").lower()) for t in titles]
    score = [sum(s in n for s in want) for n in names]
    best = max(score, default=0)
    return {i for i, s in enumerate(score) if best and s == best}


def _title(p):
    return p.get("title") or (p.get("productVariation") or {}).get("title") or ""


def note(comment):
    """Лише фраза про збірку: у коментарі є ПІБ і телефон клієнтки, їх не показуємо."""
    m = EXCEPT.search(comment or "")
    return "крім " + m.group(1).strip()[:40] if m else ""


def pick_collected(orders, imap, codes, day_end, track):
    """Зібране, що спишеться після дати залишку → [{n, code, qty, on, note}]. on — припущення бота."""
    out = []
    for o in orders:
        st = o.get("status")
        st = ((st.get("title") if isinstance(st, dict) else st) or "").strip()
        comment = o.get("managerComment") or ""
        if st in CANCEL or not COLLECTED.search(comment):
            continue
        ttn = str((o.get("delivery") or {}).get("billOfLading") or "").strip()
        if ttn:
            created = track.get(ttn, (None, ""))[0]
            if not created or created <= day_end:
                continue
        elif not in_box(o):
            continue
        ps = o.get("products") or []
        gone = missing_lines(comment, [_title(p) for p in ps])
        lines = {}
        for i, p in enumerate(ps):
            m = imap.resolve((p.get("productVariation") or {}).get("sku"), _title(p))
            if m and m[0] in codes:
                x = lines.setdefault((m[0], i not in gone), 0.0)
                lines[(m[0], i not in gone)] = x + m[1] * float(p.get("quantity") or 0)
        at = iso_dt(o.get("createdAt"))
        for c in order_gifts(o, at.astimezone(KYIV).date() if at else None):
            if c in codes:
                lines[(c, True)] = lines.get((c, True), 0.0) + 1
        out += [{"n": str(o.get("orderNumber") or o.get("number") or o.get("id") or ""), "code": c, "qty": q, "on": on,
                 "note": note(comment)} for (c, on), q in lines.items() if q]
    return sorted(out, key=lambda x: (x["n"], x["code"]))


async def load_collected(rows, day, codes):
    """rows — рядки ТОП-50 (read_sheet). Замовлення за LOOKBACK_DAYS; дата ТТН — лише для тих, що змінились після дня залишку."""
    from src.sitniks.client import SitniksClient
    now = datetime.now(KYIV)
    day_end = datetime(day.year, day.month, day.day, tzinfo=KYIV) + timedelta(days=1)
    sc = SitniksClient()
    try:
        orders = await sc.get_orders(now - timedelta(days=LOOKBACK_DAYS), now + timedelta(days=1))
    finally:
        try:
            await sc.client.aclose()
        except Exception:  # noqa
            pass
    ttns = {}
    for o in orders:
        d = o.get("delivery") or {}
        ttn, upd = str(d.get("billOfLading") or "").strip(), iso_dt(o.get("updatedAt"))
        if ttn and COLLECTED.search(o.get("managerComment") or "") and (not upd or upd >= day_end):
            phone = re.sub(r"\D", "", str((o.get("client") or {}).get("phone") or d.get("recipientPhone") or ""))
            ttns[ttn] = "38" + phone[-10:] if phone else ""
    track = await np_dates(ttns) if ttns else {}
    return pick_collected(orders, ItemMap(rows), codes, day_end, track)


# ---------- надходження ----------

def _day(serial):
    return (datetime(1899, 12, 30) + timedelta(days=int(serial))).date()


def _serial(day):
    return (day - datetime(1899, 12, 30).date()).days


def pick_receipts(vals, codes, day):
    """Рядки «Надходження» (A:J, з рядка 2) → поставки, про які варто спитати: [{key, title, date, on, items}]."""
    out = {}
    for i, r in enumerate(vals, 2):
        r = list(r) + [""] * (10 - len(r))
        if not isinstance(r[0], (int, float)) or not isinstance(r[6], (int, float)) or not r[6]:
            continue
        code, d = str(r[1]).strip(), _day(r[0])
        if code not in codes or d < day - timedelta(days=RECENT_DAYS):
            continue
        key = "|".join(str(r[9]).split("|")[:2]) or f"рядок {i}"
        com = str(r[8])
        m = re.search(r"№\s*(\S+)", com)
        frm = re.search(r"від (\d\d\.\d\d)", com)
        title = (f"№ {m.group(1)}" if m else str(r[7]) or "без номера") + (f" від {frm.group(1)}" if frm else "")
        x = out.setdefault((key, d), {"key": key, "title": title, "supplier": str(r[7]), "date": d, "on": d <= day, "items": []})
        x["items"].append({"row": i, "code": code, "qty": r[6], "name": str(r[2]), "unit": str(r[3]), "note": com,
                           "rowkey": str(r[9])})
    return sorted(out.values(), key=lambda x: (x["date"], x["title"]))


def load_receipts(svc, codes, day):
    vals = svc.values().get(spreadsheetId=SPREADSHEET_ID, range=f"'{RECEIPTS}'!A2:J3000",
                            valueRenderOption="UNFORMATTED_VALUE", dateTimeRenderOption="SERIAL_NUMBER",
                            ).execute().get("values", [])
    return pick_receipts(vals, codes, day)


def receipt_moves(deliveries, day, today):
    """Відповіді → [(рядок, код, ключ, стара дата, нова дата, позначка)]; збіглося з таблицею — нічого не міняємо."""
    out = []
    for d in deliveries:
        if d["on"] and d["date"] > day:
            new, mark = day, f"приїхало до {day:%d.%m}, уже в підрахунку"
        elif not d["on"] and d["date"] <= day:
            new, mark = max(day, today) + timedelta(days=1), f"на {day:%d.%m} ще не приїхало"
        else:
            continue
        out += [(i["row"], i["code"], i["rowkey"], d["date"], new, f"{i['note']} · {mark}".strip(" ·")) for i in d["items"]]
    return out


def apply_receipts(svc, moves):
    """Рядок звіряємо за кодом, датою і ключем: поки рахували, таблицю могли змінити. → коди, які не вдалося змінити."""
    if not moves:
        return []
    vals = svc.values().get(spreadsheetId=SPREADSHEET_ID, range=f"'{RECEIPTS}'!A2:J3000",
                            valueRenderOption="UNFORMATTED_VALUE", dateTimeRenderOption="SERIAL_NUMBER",
                            ).execute().get("values", [])
    data, bad = [], []
    for row, code, key, old, new, mark in moves:
        r = (list(vals[row - 2]) if row - 2 < len(vals) else []) + [""] * 10
        if str(r[1]).strip() == code and str(r[9]) == key and r[0] == _serial(new):
            continue  # уже змінено попередньою спробою
        if str(r[1]).strip() != code or str(r[9]) != key or r[0] != _serial(old):
            bad.append(code)
            continue
        data += [{"range": f"'{RECEIPTS}'!A{row}", "values": [[_serial(new)]]},
                 {"range": f"'{RECEIPTS}'!I{row}", "values": [[mark]]}]
    if data:
        svc.values().batchUpdate(spreadsheetId=SPREADSHEET_ID, body={"valueInputOption": "RAW", "data": data}).execute()
    return bad


# ---------- зібране → колонка K ----------

def added(collected):
    """Підтверджені рядки → {код: скільки додати}."""
    out = {}
    for x in collected:
        if x["on"]:
            out[x["code"]] = out.get(x["code"], 0) + x["qty"]
    return out


def counted_totals(log, session):
    """Останнє «пораховано» кожного коду в цій сесії → {код: число з полиці}."""
    return {str(r[3]): r[7] for r in log if str(r[1]) == session and r[2] == "пораховано" and isinstance(r[7], (int, float))}


def apply_collected(svc, session, collected, who, uid):
    """K = пораховане на полиці + зібране. База — з журналу, тому повтор не додає вдруге. → {код: (полиця, додано)}."""
    from src.purchasing import stocktake as st
    add = added(collected)
    log = st.read_log(svc)
    base = counted_totals(log, session)
    before = {str(r[3]) for r in log if str(r[1]) == session and r[2] == EVENT}  # раніше додали, а тепер зняли галочку
    col = svc.values().get(spreadsheetId=SPREADSHEET_ID, range=f"'{TOP}'!C{FIRST}:C{LAST}").execute().get("values", [])
    row = {str(x[0]).strip(): n for n, x in enumerate(col, FIRST) if x}
    done = {c: (base[c], round(add.get(c, 0))) for c in set(add) | before if c in base and c in row}
    if done:
        svc.values().batchUpdate(spreadsheetId=SPREADSHEET_ID, body={"valueInputOption": "RAW", "data": [
            {"range": f"'{TOP}'!K{row[c]}", "values": [[b + a]]} for c, (b, a) in done.items()]}).execute()
        nums = {c: ", ".join(sorted({x["n"] for x in collected if x["on"] and x["code"] == c})) for c in done}
        now = datetime.now(KYIV).strftime("%Y-%m-%d %H:%M:%S")
        svc.values().append(spreadsheetId=SPREADSHEET_ID, range=f"'{st.LOG}'!A1:O1", valueInputOption="RAW",
                            insertDataOption="INSERT_ROWS", body={"values": [
                                [now, session, EVENT, c, f"замовлення {nums[c]}", "", "", a, "", "", b, "", who, str(uid), ""]
                                for c, (b, a) in sorted(done.items())]}).execute()
    return {c: x for c, x in done.items() if x[1]}
