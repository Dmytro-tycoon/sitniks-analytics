"""Статистика skin.one.ua (обличчя) по каналах за один день → РНП День.

python scripts/face_channels.py 2026-09-22 [--write]

Без --write лише друкує таблицю. Правила каналів погоджено у вересні 2026,
оновлено 07.10.2026 (5 каналів, стовпці одразу перед стовпцем дня):
  - чати — за (ownerName, initialSource); бот SKIN-ONE Assistant → «Сайт прямі» (07.10.2026);
    усе, що не підпадає під канали (інші чати, замовлення без чату) → «Інстаграм»;
  - сайт — за міткою `Реклама:` у коментарі: meta → «Сайт ФБ», google → «Сайт Гугл»,
    instagram/ig (link_in_bio) → «Інстаграм»; без мітки → «Сайт прямі»;
  - день = календарна доба за Києвом; продажі/ТО/маржа без статусів з
    src/analyzer/order_status.py (як у таблиці реклами).
Рекламу сайту (рядки 55 бюджет, 57 покази, 58 кліки) беремо з дашборда Дениса
(`/api/rnp`, ключ DASH_RNP_KEY у .env): Meta-оголошення сайту → «Сайт ФБ», Google → «Сайт Гугл».
Колонку дня в 55/57/58 НЕ пишемо — там ручна сума по обох кабінетах Meta (доступу ще нема).
Пишемо рядки 40 (ТО), 42 (маржа), 45 (заявки), 46 (продажі), 47 (повторні — див.
src/analyzer/repeat_clients.py), 49 (товарів) — у 5 колонок каналів
і в колонку самого дня (сума каналів).
"""
import asyncio, json, os, re, sys, urllib.request
from pathlib import Path
from collections import defaultdict
from datetime import datetime, date, timedelta
import pytz

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import settings
from src.sitniks.client import SitniksClient
from src.sheets.client import SheetsClient
from src.analyzer.order_status import is_countable_order
from src.analyzer import repeat_clients
from src.google_ads import client as google_ads

KIEV = pytz.timezone("Europe/Kiev")
SHEET_ID = "1U-JZBWFBb-zFMpBGF-h50lFgUKtRnN5zyLkuQofiKyI"
CHANNELS = ["Інстаграм", "ФБ", "Сайт ФБ", "Сайт Гугл", "Сайт прямі"]
CHAT_CHANNEL = {  # (ownerName, initialSource) -> колонка
    ("skin.one.ua", "instagram"): "Інстаграм",
    ("Анастасія Ємець - косметолог-естетист", "facebook"): "ФБ",
    ("SKIN.ONE — косметолог онлайн", "telegram_bot"): "Інстаграм",
    ("SKIN-ONE Assistant", "telegram_bot"): "Сайт прямі",
}
DEFAULT_CHANNEL = "Інстаграм"  # усі інші джерела (07.10.2026)
# Viber і Telegram Private: новий чат виникає лише для підтвердження замовлення з форми сайту → окремою
# заявкою не рахуємо (заявка = саме замовлення з форми, канал за міткою). Повторне замовлення, оформлене
# в такому чаті без форми, — «Сайт прямі» (заявка + продаж). Користувач 08.11.2026.
SITE_CONFIRM_OWNERS = {"SKIN.ONE Viber", "SKIN. ONE"}
SITE_PREFIX = "Сайт skin-one.com.ua"
ROWS = {"to": 40, "margin": 42, "leads": 45, "sales": 46, "repeat": 47, "items": 49}
AD_ROWS = {"spend": 55, "impressions": 57, "clicks": 58}
AD_SOURCES = {"Сайт ФБ": "meta", "Сайт Гугл": "google"}  # канал → блок у /api/rnp дашборда
DASH_URL = "https://dash-two-topaz.vercel.app/api/rnp?k={key}"
UAH_FORMAT = {"type": "CURRENCY", "pattern": "#,##0[$грн.]"}
MONTHS = {1: "Січень", 2: "Лютий", 3: "Березень", 4: "Квітень", 5: "Травень", 6: "Червень", 7: "Липень",
          8: "Серпень", 9: "Вересень", 10: "Жовтень", 11: "Листопад", 12: "Грудень"}


def site_channel(comment: str) -> str:
    """Канал сайт-замовлення за міткою `Реклама:`."""
    m = re.search(r"Реклама:\s*([^/\s]+)", comment)
    src = (m.group(1).lower() if m else "")
    if src == "meta":
        return "Сайт ФБ"
    if src == "google":
        return "Сайт Гугл"
    if src in ("instagram", "ig"):  # link_in_bio з інстаграм-профілю
        return "Інстаграм"
    return "Сайт прямі"  # без мітки реклами


# Подарунок клієнтці (користувач 28.11.2026): за замовлення від 3 000 ₴ (сума після знижки, включно) ми
# оплачуємо доставку НП і даруємо маску Biodance → віднімаємо з маржі (рядок 42).
#   доставка 131 ₴ = середня по акту НП №НП-019861989 (59 відправлень від 3 000 ₴, 03–19.11.2026);
#   маска 190 ₴ = опт KR Brands 759 ₴ / 4 шт (усі 5 видів однакові);
#   сайт (замовлення з форми): з 01.11; доставка від 2 000 ₴ до 02.11 включно, з 03.11 — від 3 000;
#   чати (Інстаграм/ФБ): з 28.11 (01–27.11 не перераховуємо — маски окремою статтею в P&L);
#   самовивіз (у delivery немає міста) — лише маска.
# P&L: доставка вже є в рахунках НП (рядок 33) → у собівартості P&L відняту тут доставку додаємо назад
# (st[ch]["ship"]); маски залишаються в собівартості.
GIFT_SHIP, GIFT_MASK, GIFT_FROM = 131.0, 190.0, 3000.0
# Тест (власник 22.12.2026): доставка лишається від 3 000 ₴, маска — від 4 000 ₴ для замовлень з 01.01 по 31.01.2027.
# Продовжили / згорнули раніше — змінити MASK_TEST_TO.
MASK_TEST_FROM, MASK_TEST_TO, MASK_TEST_MIN = date(2027, 1, 1), date(2027, 1, 31), 4000.0
# 23–31.12.2026 замість маски — сироватка Vita Ion Set (від 2 500 ₴) / кушон Bloomveil (від 3 500 ₴) / обидва (від 6 000 ₴).
# Постачальник дав їх безкоштовно → собівартість 0 (власник 22.12): маску не віднімаємо, рядок подарунка з ціною 0 ₴ теж.
XMAS_GIFT_FROM, XMAS_GIFT_TO, XMAS_GIFT_SKU = date(2026, 12, 23), date(2026, 12, 31), {"U-39-20", "U-40-15"}
# З 29.12 замість сироватки — дві тканинні маски ABO, Gluta-C (UL123) + NAD+ (UL125), їх купуємо: 2 × 51 ₴ (власник 29.12).
# Від 2 500 ₴ дві маски, від 3 500 ₴ лише кушон (0 ₴), від 6 000 ₴ дві маски + кушон.
ABO_MASK_FROM, ABO_MASK_COST = date(2026, 12, 29), 102.0
SITE_GIFTS_FROM, SITE_SHIP_3000_FROM, CHAT_GIFTS_FROM = date(2026, 11, 1), date(2026, 11, 3), date(2026, 11, 28)


def gift_cost(o: dict, day: date, is_site: bool):
    """(доставка ₴, масок шт) подарунка за замовлення."""
    if day < (SITE_GIFTS_FROM if is_site else CHAT_GIFTS_FROM):
        return 0.0, 0
    to = float(o.get("totalPriceDiscount") or 0)
    ship_from = 2000.0 if is_site and day < SITE_SHIP_3000_FROM else GIFT_FROM
    mask_from = MASK_TEST_MIN if MASK_TEST_FROM <= day <= MASK_TEST_TO else GIFT_FROM
    pickup = not str((o.get("delivery") or {}).get("city") or "").strip()
    return (GIFT_SHIP if to >= ship_from and not pickup else 0.0), (1 if to >= mask_from and not xmas_gifts(day) else 0)


def xmas_gifts(day: date) -> bool:
    return XMAS_GIFT_FROM <= day <= XMAS_GIFT_TO


def abo_mask_cost(to: float, day: date) -> float:
    """Собівартість двох масок ABO у подарунок (29–31.12.2026)."""
    return ABO_MASK_COST if ABO_MASK_FROM <= day <= XMAS_GIFT_TO and (2500 <= to < 3500 or to >= 6000) else 0.0


def _cost_promo() -> dict:
    """config/morning_overrides.json → cost_promo: закупівля зі знижкою на час акції постачальника.
    {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD", "factor": 0.6, "full_cost": {sku: повна собівартість}}.
    Замовлення зберігають собівартість на момент створення, тому для позицій зі старою (повною) собівартістю
    в межах дат множимо її на factor (Rejuran ЧП −40% закупівлі, користувач 19.11.2026)."""
    try:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "morning_overrides.json")
        return json.load(open(path, encoding="utf-8")).get("cost_promo") or {}
    except Exception:
        return {}


_CP = None


def promo_cost(p: dict, day: date) -> float:
    global _CP
    if _CP is None:
        _CP = _cost_promo()
    cost = float(p.get("costPrice") or 0)
    if not _CP or not (_CP["from"] <= day.isoformat() <= _CP["to"]):
        return cost
    sku = p.get("sku") or (p.get("productVariation") or {}).get("sku")
    full = (_CP.get("full_cost") or {}).get(sku)
    if full and cost >= float(full) * 0.99:
        return cost * float(_CP.get("factor", 1))
    return cost


_CF = None


def fixed_cost(p: dict, day: date) -> float:
    """config/morning_overrides.json → cost_fix: [{"from", "to", "sku": {sku: [стара, нова]}}] — собівартість, змінена
    в Sitniks заднім числом (у вже створених замовленнях лишилась стара, а Open API рядки замовлення не змінює).
    У межах дат рядок зі старою собівартістю рахуємо за новою. Перший випадок: Usolab Bio Renaturation розпив
    20/10 мл з тари 100 мл замість 250 мл, 01–04.12.2026 262→375 і 131→187,5 (користувач 04.12)."""
    global _CF
    if _CF is None:
        try:
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "morning_overrides.json")
            _CF = json.load(open(path, encoding="utf-8")).get("cost_fix") or []
        except Exception:
            _CF = []
    cost = promo_cost(p, day)
    sku = p.get("sku") or (p.get("productVariation") or {}).get("sku")
    if sku in XMAS_GIFT_SKU and xmas_gifts(day) and float((p.get("offerPriceDiscount") if p.get("offerPriceDiscount") is not None else p.get("price")) or 0) == 0:
        return 0.0
    for f in _CF:
        old_new = (f.get("sku") or {}).get(sku)
        if old_new and f["from"] <= day.isoformat() <= f["to"] and abs(cost - float(old_new[0])) < 0.01:
            return float(old_new[1])
    return cost


async def collect(day: date, site_overrides: dict = None) -> dict:
    """site_overrides: {order_id: канал} — рішення користувача по окремих замовленнях
    (config/morning_overrides.json → rnp_site_channel), напр. «без UTM (fbclid)» → «Сайт ФБ».
    У st["_orders"][канал] — {№ замовлення: сума} врахованих продажів (для звіту змін)."""
    site_overrides = {str(k): v for k, v in (site_overrides or {}).items()}
    s = SitniksClient()
    a = KIEV.localize(datetime(day.year, day.month, day.day))
    b = a + timedelta(days=1)
    orders = await s.get_orders_exact(a, b)
    index = repeat_clients.load_index()
    # межі в UTC: фільтри Sitniks ігнорують часовий пояс у рядку дати
    new_chats = await s.get_all_chats(a.astimezone(pytz.utc), b.astimezone(pytz.utc), by_first_message=True)

    st = {c: defaultdict(float) for c in CHANNELS}
    st["_orders"] = {c: {} for c in CHANNELS}
    new_ids = set()
    for c in new_chats:
        new_ids.add(c["id"])
        if c.get("ownerName") in SITE_CONFIRM_OWNERS:
            continue  # чат підтвердження замовлення з форми — заявку вже дає саме замовлення
        ch = CHAT_CHANNEL.get((c.get("ownerName"), c.get("initialSource")), DEFAULT_CHANNEL)
        st[ch]["leads"] += 1

    chat_cache = {}
    for o in orders:
        comment = o.get("managerComment") or ""
        is_site = SITE_PREFIX in comment
        if is_site:  # менеджер може дописати нотатку на початку
            ch = site_overrides.get(str(o.get("id"))) or site_channel(comment)
            st[ch]["leads"] += 1
        else:
            cid = o.get("chatId")
            if not cid:
                ch = DEFAULT_CHANNEL
                st[ch]["leads"] += 1
            else:
                if cid not in chat_cache:
                    chat_cache[cid] = await s.get_chat(cid)
                    await asyncio.sleep(0.3)
                chat = chat_cache[cid]
                if chat.get("ownerName") in SITE_CONFIRM_OWNERS:
                    ch = "Сайт прямі"  # повторне замовлення через Viber/Telegram без форми
                    st[ch]["leads"] += 1  # новий чат цих джерел заявкою не рахувався
                else:
                    ch = CHAT_CHANNEL.get((chat.get("ownerName"), chat.get("initialSource")), DEFAULT_CHANNEL)
                    if cid not in new_ids:
                        st[ch]["leads"] += 1  # замовлення з діючого чату
        if not is_countable_order(o):
            continue
        to = float(o.get("totalPriceDiscount") or 0)
        cost = sum(fixed_cost(p, day) * float(p.get("quantity") or 1) for p in o.get("products", [])) + abo_mask_cost(to, day)
        st[ch]["to"] += to
        ship, masks = gift_cost(o, day, is_site)
        st[ch]["margin"] += to - cost - ship - masks * GIFT_MASK
        st[ch]["ship"] += ship
        st[ch]["masks"] += masks
        st[ch]["sales"] += 1
        st[ch]["repeat"] += repeat_clients.is_repeat(o, index)
        st[ch]["items"] += sum(float(p.get("quantity") or 1) for p in o.get("products", []))
        st["_orders"][ch][str(o.get("orderNumber") or o.get("id"))] = round(to, 2)
    # покупки дня → в індекс (перші покупки нових клієнтів)
    if repeat_clients.update_index(index, orders):
        repeat_clients.save_index(index)
    return st


def fetch_site_ads(day: date) -> dict:
    """{канал: {spend, impressions, clicks}} реклами сайту за день.
    «Сайт Гугл» — напряму з Google Ads API (з 04.11.2026), «Сайт ФБ» — з дашборда Дениса.
    Якщо одне з джерел недоступне — інший канал однаково повертаємо (рядки недоступного каналу не чіпаємо)."""
    out = {}
    key = os.getenv("DASH_RNP_KEY") or getattr(settings, "DASH_RNP_KEY", "")
    dash = {}
    if key:
        try:
            with urllib.request.urlopen(DASH_URL.format(key=key), timeout=60) as r:
                dash = json.load(r)
        except Exception as e:
            print(f"  ⚠️ дашборд недоступний ({type(e).__name__}) — рядки 55/57/58 «Сайт ФБ» за {day} не чіпаю")
    for ch, block in AD_SOURCES.items():
        d = ((dash.get(block) or {}).get("days") or {}).get(day.isoformat())
        if d:
            out[ch] = {k: d.get(k) or 0 for k in AD_ROWS}
    if os.getenv("GOOGLE_ADS_REFRESH_TOKEN"):
        try:
            out["Сайт Гугл"] = google_ads.day_totals(day)
        except Exception as e:
            print(f"  ⚠️ Google Ads API ({type(e).__name__}: {str(e)[:80]}) — «Сайт Гугл» беру з дашборда")
    return out


def write(day: date, st: dict, ads: dict, skip_ad_channels=()):
    """skip_ad_channels — канали, чиї 55/57/58 введені вручну (зі скрінів кабінету): не перезаписуємо."""
    sh = SheetsClient(settings.GOOGLE_SERVICE_ACCOUNT_FILE, SHEET_ID)
    tab = f"'РНП День ({MONTHS[day.month]})'"
    hdr = sh._service.spreadsheets().values().get(
        spreadsheetId=SHEET_ID, range=f"{tab}!A38:GZ39").execute()["values"]
    dates, names = hdr[0], hdr[1]
    start = dates.index(str(day.day))
    data = []
    # Колонки каналів стоять одразу ПЕРЕД колонкою дня (BL–BP → BQ=28).
    window = list(range(start - 1, start - 1 - len(CHANNELS), -1))  # рівно 5 колонок перед днем
    for ch in CHANNELS:
        idx = next((i for i in window if 0 <= i < len(names) and names[i] == ch), None)
        if idx is None:
            raise RuntimeError(f"Не знайдено колонку «{ch}» поруч із {day}")
        col = sh._col_index_to_letter(idx)
        print(f"  {ch} → колонка {col}")
        for k, row in ROWS.items():
            v = round(st[ch][k], 2) if k in ("to", "margin") else int(round(st[ch][k]))
            data.append({"range": f"{tab}!{col}{row}", "values": [[v]]})
    # Реклама сайту (55/57/58) — лише колонки «Сайт ФБ» / «Сайт Гугл»
    for ch, vals in ads.items():
        if ch in skip_ad_channels:
            continue
        idx = next(i for i in window if 0 <= i < len(names) and names[i] == ch)
        col = sh._col_index_to_letter(idx)
        for k, row in AD_ROWS.items():
            v = round(float(vals[k]), 2) if k == "spend" else int(vals[k])
            data.append({"range": f"{tab}!{col}{row}", "values": [[v]]})
    # Колонка самого дня = сума каналів (ті самі рядки)
    day_col = sh._col_index_to_letter(start)
    print(f"  Разом → колонка {day_col}")
    for k, row in ROWS.items():
        total = sum(st[ch][k] for ch in CHANNELS)
        v = round(total, 2) if k in ("to", "margin") else int(round(total))
        data.append({"range": f"{tab}!{day_col}{row}", "values": [[v]]})
    sh._service.spreadsheets().values().batchUpdate(
        spreadsheetId=SHEET_ID, body={"valueInputOption": "RAW", "data": data}).execute()

    # Гроші (рядки 40, 42) — у гривнях: скопійовані колонки бувають у форматі $
    sheet_id = next(
        x["properties"]["sheetId"]
        for x in sh._service.spreadsheets().get(spreadsheetId=SHEET_ID, fields="sheets.properties").execute()["sheets"]
        if x["properties"]["title"] == tab.strip("'")
    )
    first = start - len(CHANNELS)
    reqs = [{
        "repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": row - 1, "endRowIndex": row,
                      "startColumnIndex": first, "endColumnIndex": start + 1},
            "cell": {"userEnteredFormat": {"numberFormat": UAH_FORMAT}},
            "fields": "userEnteredFormat.numberFormat",
        }
    } for row in (ROWS["to"], ROWS["margin"], AD_ROWS["spend"])]
    sh._service.spreadsheets().batchUpdate(spreadsheetId=SHEET_ID, body={"requests": reqs}).execute()


if __name__ == "__main__":
    day = date.fromisoformat(sys.argv[1])
    st = asyncio.run(collect(day))
    print(f"{'':12}{'ТО':>10}{'Маржа':>10}{'Заявок':>8}{'Продажі':>9}{'Повт.':>7}{'Товарів':>9}")
    for ch in CHANNELS:
        d = st[ch]
        print(f"{ch:12}{d['to']:>10.2f}{d['margin']:>10.2f}{d['leads']:>8.0f}{d['sales']:>9.0f}{d['repeat']:>7.0f}{d['items']:>9.0f}")
    print(f"{'Разом':12}{sum(st[c]['to'] for c in CHANNELS):>10.2f}{sum(st[c]['margin'] for c in CHANNELS):>10.2f}"
          f"{sum(st[c]['leads'] for c in CHANNELS):>8.0f}{sum(st[c]['sales'] for c in CHANNELS):>9.0f}"
          f"{sum(st[c]['repeat'] for c in CHANNELS):>7.0f}"
          f"{sum(st[c]['items'] for c in CHANNELS):>9.0f}")
    ads = fetch_site_ads(day)
    for ch, v in ads.items():
        print(f"Реклама {ch}: {v['spend']} ₴, показів {v['impressions']}, кліків {v['clicks']}")
    if "--write" in sys.argv:
        write(day, st, ads)
        print("✅ записано")
