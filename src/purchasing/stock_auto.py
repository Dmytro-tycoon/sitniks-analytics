"""Автозалишок ТОП-50 (12.12.2026).

Таблиця «Закуп товару», вкладка «Закуп ТОП-50» (рядки 2–52):
  K — залишок на інвентаризації, L — дата інвентаризації (вписує закупівельниця);
  скрипт пише M «надійшло», N «продано», O «повернення», Q «в резерві», Y «в дорозі» (дата надходження ще не настала;
  «Замовити» її враховує, щоб не замовити двічі), P = K + M − N + O (формула в таблиці).

Правила:
  • Інвентаризацію рахують ПІСЛЯ відправок дня → продажі й надходження списуються/додаються з НАСТУПНОГО дня.
  • Продано = замовлення Sitniks (не скасовані) з ТТН, створеною після дати інвентаризації (дата — Нова Пошта
    DateCreated), або самовивіз «Виконано» без ТТН (дата — done_dt).
  • Повернення = такі ж відправлення зі статусом НП «відмова / припинено зберігання».
  • Подарунки акції до 31.12.2026 (кушон, Vita Ion-C) беремо з коментаря менеджерки — див. gifts.py.
  • В резерві = відкриті замовлення без ТТН за RESERVE_DAYS днів + усі зібрані («зібрано» в коментарі), хоч би які давні:
    їхній товар інвентаризація додає до залишку (stocktake.py), але він уже чийсь.
  • Розпив (тип «розпив») рахуємо в мл: обʼєм з назви товару («Обʼєм - 20» / «, 20 мл») або з кінця SKU;
    пакування — у штуках за точним SKU.
  • Надходження — вкладка «Надходження»: дата, код, колонка G «разом в од. таблиці».

Запуск: PYTHONPATH=. python -m src.purchasing.stock_auto [--dry]
"""
import asyncio
import base64
import json
import math
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from google.oauth2 import service_account
from googleapiclient.discovery import build

from src.config import settings
from src.purchasing.gifts import order_gifts
from src.novaposhta.client import NovaPooshtaClient
from src.sitniks.client import SitniksClient

try:
    from zoneinfo import ZoneInfo
    KYIV = ZoneInfo("Europe/Kyiv")
except Exception:  # pragma: no cover
    KYIV = timezone(timedelta(hours=2))

SPREADSHEET_ID = os.getenv("PURCHASE_SHEET_ID", "185DZk7FWhrdZ7Vgb1iHCXqcj6LWc0SwWjxCUkifoHQ8")
TOP = "Закуп ТОП-50"
RECEIPTS = "Надходження"
FIRST, LAST = 2, 52
CANCEL = {"Відмінено", "Відмовилась", "Не було в наявності", "Не підтверджено"}
DONE_NO_TTN = {"Виконано"}
PACK_ALIAS = {"U-12-31": "U-12-30"}  # той самий товар із другим SKU в Sitniks (30.12: продаж не списувався)
COLLECTED = re.compile(r"зібран", re.I)  # «✅зібрано», «❗️зібрано крім …» у коментарі: товар уже не на полиці
NP_RETURN = {"102", "103", "105", "108"}
LOOKBACK_DAYS = 45  # замовлення, створені раніше за інвентаризацію, можуть відправитись після неї
RESERVE_DAYS = 7  # «в резерві» — лише відкриті замовлення за останні 7 днів (старі «Новий» — завислі)


def in_box(order):
    """Зібране, але ще в нас: відкритий статус і «зібрано» в коментарі. «Відправлено» без ТТН — уже поїхало."""
    s = order.get("status")
    s = ((s.get("title") if isinstance(s, dict) else s) or "").strip()
    return s.startswith(("Новий", "В роботі", "ТТН сформовано")) and bool(COLLECTED.search(order.get("managerComment") or ""))


def _creds():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    b64 = os.getenv("GOOGLE_SERVICE_ACCOUNT_B64", "")
    if b64:
        return service_account.Credentials.from_service_account_info(json.loads(base64.b64decode(b64)), scopes=scopes)
    return service_account.Credentials.from_service_account_file(settings.GOOGLE_SERVICE_ACCOUNT_FILE, scopes=scopes)


def serial_to_dt(v):
    """Серійна дата Google (дні від 30.12.1899) → кінець того дня за Києвом (aware)."""
    if v in ("", None):
        return None
    if isinstance(v, str):
        try:
            d = datetime.strptime(v.strip(), "%d.%m.%Y")
        except ValueError:
            return None
    else:
        d = datetime(1899, 12, 30) + timedelta(days=float(v))
    return datetime(d.year, d.month, d.day, tzinfo=KYIV) + timedelta(days=1)  # «після цього дня»


def parse_np_dt(s):
    if not s:
        return None
    for fmt in ("%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.strip(), fmt).replace(tzinfo=KYIV)
        except ValueError:
            pass
    return None


def iso_dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def done_dt(order):
    """Коли видали самовивіз. completedAt Sitniks не віддає (28.12: порожній у всіх 2067 замовленнях), тому беремо
    останню зміну замовлення або доставки — ранішу з двох, щоб пізніша правка коментаря менше зсувала дату."""
    done = iso_dt(order.get("completedAt"))
    if done:
        return done
    dates = [iso_dt(x) for x in (order.get("updatedAt"), (order.get("delivery") or {}).get("updatedAt")) if x]
    return min(dates) if dates else None


def volume_ml(sku: str, title: str):
    m = re.search(r"Об'єм\s*-\s*(\d+)", title or "") or re.search(r",\s*(\d+)\s*мл", title or "")
    if m:
        return int(m.group(1))
    m = re.search(r"-(\d+)$", sku or "")
    return int(m.group(1)) if m else None


DECANT_MAP_FILE = os.path.join(os.path.dirname(__file__), "..", "..", "config", "stock_decant_map.json")


class ItemMap:
    """SKU рядка замовлення → (код рядка таблиці, множник).

    Пакування — точний SKU. Розпив — SKU зі списку рядка (колонка X) або з config/stock_decant_map.json
    (класифікація розпив/пакування з аналізу 12.12). Невідомі SKU з префіксом коду розпиву — у self.unknown
    (новий об'єм: додати в мапу після перевірки, щоб не сплутати з заводським пакуванням).
    """

    def __init__(self, rows):
        try:
            dmap = json.load(open(DECANT_MAP_FILE, encoding="utf-8"))
        except Exception:
            dmap = {}
        codes = {r["code"] for r in rows if r["type"] == "розпив"}
        self.pack = {r["code"] for r in rows if r["type"] == "пакування"}
        self.decant = {s: c for s, c in dmap.items() if c in codes}
        for r in rows:
            if r["type"] == "розпив":
                for s in r["skus"]:
                    self.decant[s] = r["code"]
        self.prefixes = tuple(c + "-" for c in codes if re.match(r"^[A-Z]+-\d+$", c))
        self.unknown = defaultdict(int)

    def resolve(self, sku, title):
        if not sku:
            return None
        sku = PACK_ALIAS.get(sku, sku)
        if sku in self.pack:
            return sku, 1.0
        code = self.decant.get(sku)
        if code is None:
            if sku.startswith(self.prefixes):
                self.unknown[sku] += 1
            return None
        ml = volume_ml(sku, title)
        if not ml:
            self.unknown[sku] += 1
            return None
        return code, float(ml)


def read_sheet(svc):
    vals = svc.values().get(
        spreadsheetId=SPREADSHEET_ID, range=f"'{TOP}'!A{FIRST}:X{LAST}",
        valueRenderOption="UNFORMATTED_VALUE", dateTimeRenderOption="SERIAL_NUMBER",
    ).execute().get("values", [])
    rows = []
    for i, r in enumerate(vals, FIRST):
        r = r + [""] * (24 - len(r))
        if not r[2]:
            continue
        rows.append({
            "row": i, "type": r[1], "code": str(r[2]).strip(), "inv": r[10], "inv_dt": serial_to_dt(r[11]),
            "skus": [s.strip() for s in str(r[23]).split(",") if s.strip()],
        })
    rec = svc.values().get(
        spreadsheetId=SPREADSHEET_ID, range=f"'{RECEIPTS}'!A2:G2000",
        valueRenderOption="UNFORMATTED_VALUE", dateTimeRenderOption="SERIAL_NUMBER",
    ).execute().get("values", [])
    receipts = []
    for r in rec:
        r = r + [""] * (7 - len(r))
        if r[1] and isinstance(r[6], (int, float)):
            d = serial_to_dt(r[0])
            if d:
                receipts.append({"day_end": d, "code": str(r[1]).strip(), "qty": float(r[6])})
    return rows, receipts


async def np_dates(ttns_phones):
    """{ttn: (DateCreated aware, StatusCode)} через TrackingDocument (100 за запит)."""
    out = {}
    np = NovaPooshtaClient(settings.NP_ACCOUNTS[0]["key"])
    try:
        items = list(ttns_phones.items())
        for i in range(0, len(items), 100):
            part = [{"DocumentNumber": t, "Phone": p} for t, p in items[i:i + 100]]
            data = {}
            for a in range(4):
                try:
                    data = await np._call("TrackingDocument", "getStatusDocuments", {"Documents": part})
                    break
                except Exception as e:  # noqa
                    print(f"[stock_auto] NP retry {a + 1}: {str(e)[:120]}", flush=True)
                    await asyncio.sleep(5)
            for x in data.get("data", []) or []:
                out[str(x.get("Number"))] = (parse_np_dt(x.get("DateCreated")), str(x.get("StatusCode")))
            await asyncio.sleep(0.6)
    finally:
        await np.client.aclose()
    return out


def split_receipts(receipts, inv_dt, now):
    """Надходження після дня інвентаризації → {код: (вже прийшло, в дорозі)}. В дорозі = дата надходження пізніше сьогодні."""
    today_end = datetime(now.year, now.month, now.day, tzinfo=KYIV) + timedelta(days=1)
    out = {}
    for rc in receipts:
        d = inv_dt.get(rc["code"])
        if d and rc["day_end"] > d:
            got, way = out.get(rc["code"], (0.0, 0.0))
            out[rc["code"]] = (got, way + rc["qty"]) if rc["day_end"] > today_end else (got + rc["qty"], way)
    return out


# та сама банка продається клієнтці цілою (шт) і йде на розпив (мл): {код розпиву: (код пакування, мл у банці)}
SHARED_JARS = {"U-5": ("U-5-100", 100), "U-29": ("U-29-70", 70)}


def open_jars(start_ml, events, vol, jars, jars_from):
    """Розпив списується з відкритої банки; закінчилась — відкривається наступна ціла.

    events = [(дата, ±мл)] після інвентаризації розпиву; jars — скільки цілих банок можна відкрити;
    jars_from — дата інвентаризації цілих (відкриті раніше вже не пораховані серед цілих).
    → (відкрито всього, з них зняти з цілих за інвентаризацією).
    """
    rem, opened, taken = float(start_ml), 0, 0
    for d, delta in sorted(events, key=lambda e: e[0]):
        rem += delta
        if rem >= -0.01:
            continue
        need = math.ceil((-rem - 0.01) / vol)
        if d > jars_from:
            need = min(need, max(0, int(jars) - taken))
            taken += need
        opened += need
        rem += need * vol
    return opened, taken


async def compute(rows, receipts, now=None):
    now = now or datetime.now(KYIV)
    active = [r for r in rows if r["inv"] not in ("", None) and r["inv_dt"]]
    res = {r["code"]: {"in": 0.0, "way": 0.0, "sold": 0.0, "ret": 0.0, "res": 0.0} for r in rows}
    inv_dt = {r["code"]: r["inv_dt"] for r in active}
    for code, (got, way) in split_receipts(receipts, inv_dt, now).items():
        res[code]["in"], res[code]["way"] = got, way
    imap = ItemMap(rows)
    since = min(inv_dt.values()) if inv_dt else now
    sc = SitniksClient()
    try:
        orders = await sc.get_orders(since - timedelta(days=LOOKBACK_DAYS), now + timedelta(days=1))
    finally:
        try:
            await sc.client.aclose()
        except Exception:
            pass
    ttn_phone = {}
    parsed = []
    gifts_n = defaultdict(int)
    for o in orders:
        st = ((o.get("status") or {}).get("title") if isinstance(o.get("status"), dict) else o.get("status")) or ""
        st = st.strip()
        if st in CANCEL:
            continue
        lines = []
        for p in o.get("products") or []:
            var = p.get("productVariation") or {}
            sku = var.get("sku")
            title = p.get("title") or var.get("title") or ""
            q = float(p.get("quantity") or 0)
            m = imap.resolve(sku, title)
            if m:
                lines.append((m[0], m[1] * q))
        created_at = iso_dt(o.get("createdAt"))
        for code in order_gifts(o, created_at.astimezone(KYIV).date() if created_at else None):
            if code in res:  # подарунок лише в коментарі, рядка в замовленні немає
                lines.append((code, 1.0))
                gifts_n[code] += 1
        if not lines:
            continue
        d = o.get("delivery") or {}
        ttn = str(d.get("billOfLading") or "").strip()
        phone = re.sub(r"\D", "", str((o.get("client") or {}).get("phone") or d.get("recipientPhone") or ""))
        if ttn:
            ttn_phone[ttn] = phone[-12:] if phone.startswith("380") else ("38" + phone[-10:] if phone else "")
        parsed.append((st, ttn, done_dt(o), lines, created_at, in_box(o)))
    track = await np_dates(ttn_phone) if ttn_phone else {}
    events = defaultdict(list)  # розпив зі спільних банок: (дата, ±мл)
    fresh = now - timedelta(days=RESERVE_DAYS)
    for st, ttn, done_at, lines, created_at, collected in parsed:
        if ttn:
            created, code = track.get(ttn, (None, ""))
            shipped = created
            returned = code in NP_RETURN
        elif st in DONE_NO_TTN:
            shipped, returned = done_at, False
        else:
            shipped, returned = None, False
        for code_, qty in lines:
            d0 = inv_dt.get(code_)
            if not d0:
                continue
            if shipped is None:
                if not ttn and created_at and (collected or created_at >= fresh):
                    res[code_]["res"] += qty
                continue
            if shipped > d0:
                res[code_]["sold"] += qty
                if returned:
                    res[code_]["ret"] += qty
                elif code_ in SHARED_JARS:
                    events[code_].append((shipped, -qty))
    inv = {r["code"]: r["inv"] for r in active}
    today_end = datetime(now.year, now.month, now.day, tzinfo=KYIV) + timedelta(days=1)
    for dec, (pack, vol) in SHARED_JARS.items():
        if not all(isinstance(inv.get(c), (int, float)) for c in (dec, pack)):  # потрібні обидві інвентаризації
            continue
        ev = events[dec] + [(rc["day_end"], rc["qty"]) for rc in receipts
                            if rc["code"] == dec and inv_dt[dec] < rc["day_end"] <= today_end]
        p = res[pack]
        opened, taken = open_jars(inv[dec], ev, vol, inv[pack] + p["in"] - p["sold"] + p["ret"], inv_dt[pack])
        res[dec]["open"], p["open"] = opened * vol, -taken
    if gifts_n:
        print("[stock_auto] подарунки з коментарів:", dict(gifts_n), flush=True)
    if imap.unknown:
        print("[stock_auto] невідомі SKU (не враховано):", dict(imap.unknown), flush=True)
    return res, active, len(orders), len(ttn_phone), sum(1 for t in ttn_phone if t not in track)


def write(svc, rows, res, now, stats):
    data = []
    shared = set(SHARED_JARS) | {p for p, _ in SHARED_JARS.values()}
    for r in rows:
        x = res[r["code"]]
        has = r["inv"] not in ("", None) and r["inv_dt"]
        data.append({"range": f"'{TOP}'!M{r['row']}:O{r['row']}",
                     "values": [[round(x["in"]), round(x["sold"]), round(x["ret"])] if has else ["", "", ""]]})
        data.append({"range": f"'{TOP}'!Q{r['row']}", "values": [[round(x["res"]) if has else ""]]})
        data.append({"range": f"'{TOP}'!Y{r['row']}", "values": [[round(x["way"]) if has else ""]]})
        if r["code"] in shared:
            data.append({"range": f"'{TOP}'!AA{r['row']}", "values": [[x.get("open", "") if has else ""]]})
    data.append({"range": f"'{TOP}'!P1", "values": [[f"ЗАЛИШОК ЗАРАЗ (авто) · оновлено {now:%d.%m %H:%M}"]]})
    svc.values().batchUpdate(spreadsheetId=SPREADSHEET_ID,
                             body={"valueInputOption": "RAW", "data": data}).execute()


async def run(dry=False):
    svc = build("sheets", "v4", credentials=_creds(), cache_discovery=False).spreadsheets()
    if not dry:  # спершу дописати надходження з журналу рахунків (нові підтверджені артикули)
        try:
            from src.purchasing.receipts import sync as receipts_sync
            print(f"[stock_auto] надходження з рахунків: +{len(receipts_sync(svc))}", flush=True)
        except Exception as e:  # noqa
            print(f"[stock_auto] надходження з рахунків: помилка {type(e).__name__}: {e}", flush=True)
    rows, receipts = read_sheet(svc)
    now = datetime.now(KYIV)
    res, active, n_orders, n_ttn, n_missing = await compute(rows, receipts, now)
    print(f"[stock_auto] позицій з інвентаризацією {len(active)}/{len(rows)}, замовлень {n_orders}, "
          f"ТТН {n_ttn} (без дати НП {n_missing}), надходжень {len(receipts)}", flush=True)
    if not dry:
        write(svc, rows, res, now, None)
        try:  # жовтий колір товарів-локомотивів у «Закуп 9 та 30»
            from src.purchasing.loco_colors import update as loco_colors
            loco_colors(svc)
        except Exception as e:  # noqa
            print(f"[loco_colors] помилка {type(e).__name__}: {str(e)[:200]}", flush=True)
    return res, active


if __name__ == "__main__":
    asyncio.run(run(dry="--dry" in sys.argv))
