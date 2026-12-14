"""«Звіт по менеджерам»: конверсія та винагорода менеджерок окремо по каналах Instagram / Facebook / Сайт.

  python scripts/managers_sheet.py create 2026-11      # створити вкладку «Листопад 26» (каркас + формули)
  python scripts/managers_sheet.py motivation          # таблиці коефіцієнтів FB і сайту на «Мотивація»
  python scripts/managers_sheet.py scale2|scale3       # шкала IG/FB з AGENT_FROM («Ціна?») / DG_FROM («Хочу Догляд!»)
  python scripts/managers_sheet.py 2026-11-02 [--write]  # порахувати день (без --write лише друк)

Винагорода за день = 3% × (ТО Instagram × К_Instagram + ТО Facebook × К_Facebook + ТО Сайт × К_Сайт),
К — з таблиць на вкладці «Мотивація» за конверсією каналу за день (погоджено 30.10.2026).

Ліди / продажі (на менеджерку = assignedManagerName чату / відповідальна замовлення; уточнено з користувачем 30.10):
  - Instagram: нові чати skin.one.ua (джерело instagram; однойменне джерело TikTok — НЕ рахуємо)
    + замовлення з діючих чатів skin.one.ua; + замовлення без чату та з бота «SKIN.ONE — косметолог онлайн»
    (рахуються як замовлення Instagram: продаж і лід);
  - Facebook: нові чати «Анастасія Ємець - косметолог-естетист» + замовлення з діючих чатів;
  - Сайт: нові чати Viber («SKIN.ONE Viber»), Telegram («SKIN. ONE») і бота SKIN-ONE Assistant
    + замовлення з діючих чатів цих джерел; продажі — ці замовлення та замовлення з форми сайту
    (форма без чату — продаж без ліда).
  Канал замовлення визначаємо за його чатом (поле «канал продажу» в Sitniks для Instagram підписане «Tik-Tok»).
Продажі / ТО — без скасованих і неоплачених (order_status.py). День менеджерки рахуємо,
лише якщо в неї є хоча б одне замовлення (інакше в чатах «висять» перепризначені на вихідних).
"""
import asyncio
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import pytz

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("REPEAT_INDEX_PATH", str(Path.home() / "Documents" / "sitniks-analytics" / "data" / "client_first_purchase.json"))
from src.config import settings  # noqa: E402
from src.sitniks.client import SitniksClient  # noqa: E402
from src.sheets.client import SheetsClient  # noqa: E402
from src.analyzer.order_status import is_countable_order  # noqa: E402
from src.analyzer import repeat_clients  # noqa: E402

KIEV = pytz.timezone("Europe/Kiev")
# Ліди з нових чатів фіксуємо при першому підрахунку дня (користувач 01.12.2026): чати, перепризначені пізніше
# на іншу менеджерку, не повинні зменшувати ліди (і піднімати конверсію/коефіцієнт). Файл поза репозиторієм.
LEADS_FROZEN_PATH = Path(os.getenv("MGR_LEADS_FROZEN_PATH") or
                         Path.home() / "Documents" / "sitniks-analytics" / "data" / "mgr_leads_frozen.json")
SHEET_ID = "19RzfWqbF-SUA6-sBBj8vM4lJS5P33IJ9er3UBLpshgs"
MOTIVATION = "Мотивація"
MONTHS = {1: "Січень", 2: "Лютий", 3: "Березень", 4: "Квітень", 5: "Травень", 6: "Червень", 7: "Липень",
          8: "Серпень", 9: "Вересень", 10: "Жовтень", 11: "Листопад", 12: "Грудень"}
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "нд"]
# Sitniks (fullname відповідальної / assignedManagerName) → назва блоку в таблиці
MANAGERS = {"Єлизавета": "Ліза", "Елизавета": "Ліза", "Діана Кириченко 2": "Діана",
            "Вікторія Тумаш 2": "Віка", "Вікторія Тумаш": "Віка", "Даша": "Даша"}  # «Вікторія Тумаш» — другий акаунт Віки (25.11)
BLOCKS = ["Ліза", "Діана", "Віка", "Даша"]
CHANNELS = ["Instagram", "Facebook", "Сайт"]
FB_OWNER = "Анастасія Ємець - косметолог-естетист"
IG_OWNER = "skin.one.ua"
SITE_OWNERS = {"SKIN.ONE Viber", "SKIN. ONE", "SKIN-ONE Assistant"}
SITE_PREFIX = "Сайт skin-one.com.ua"
SITE_LOOKBACK = 14  # днів (з 25.11; було 7 — №18924 підтвердили через 13 днів): замовлення з сайту, створені раніше й підтверджені в цей день
NEW_TABLES = {  # погоджено 30.10.2026 (сайт змінено 08.11.2026: план 60% → 55%); Instagram — чинна таблиця B1:D8
    "Facebook": ("F", 0.08, [(0.12, 1.3), (0.10, 1.1), (0.08, 1), (0.06, 0.85), (0.04, 0.75), (0, 0.7)]),
    "Сайт": ("J", 0.55, [(0.70, 1.3), (0.62, 1.1), (0.55, 1), (0.45, 0.85), (0.35, 0.75), (0, 0.7)]),  # 08.11
}

# Агент «Ціна?» (рішення власника 03.12.2026, варіант Б): з 04.12 чат, де на «ціна» відповів лише агент,
# а клієнтка після його відповіді більше не писала, — НЕ лід менеджерки. Щоб винагорода лишилась на рівні,
# з цього дня Instagram і Facebook рахуються за новою шкалою (пороги ×≈1,5; модель на листопаді: 70 120 → 70 595 ₴).
# Шкалу звірити на реальних даних 14.12.2026.
AGENT_FROM = date(2026, 12, 4)
# Агент «Хочу Догляд!» (LIVE 11.12.2026; власник 13.12: нова шкала з 12.12): його чати без відповіді клієнтки
# теж не ліди (agent_only_chats бере всі записи price_agent_log). 12.12: ліди IG −12%, FB −14% →
# пороги v2 ×1,14 / ×1,16 (модель 04–11.12: винагорода без змін). Звірити 18.12.
DG_FROM = date(2026, 12, 12)
# (колонка «Факт», колонка «Коефіцієнт», перший рядок шкали) на «Мотивація»; шкала — 6 рядків.
# v2 власник переніс у B10:H17 (13.12), v3 — під нею B19:H26.
COEF_COLS = {"Instagram": ("C", "D", 3), "Facebook": ("G", "H", 3), "Сайт": ("K", "L", 3)}
COEF_COLS_V2 = {"Instagram": ("C", "D", 12), "Facebook": ("G", "H", 12), "Сайт": ("K", "L", 3)}
COEF_COLS_V3 = {"Instagram": ("C", "D", 21), "Facebook": ("G", "H", 21), "Сайт": ("K", "L", 3)}
V2_TABLES = {  # (колонка «План», рядок заголовка, план, пороги)
    # 14.12.2026 (власник): перекалібровано на факті 04–11.12 — агент прибирав IG 11% / FB 18% лідів (не 33/32%)
    # → стара шкала × 1,13 / × 1,22 (було 37%/12% план)
    "Instagram": ("B", 10, 0.28, [(0.33, 1.3), (0.31, 1.1), (0.28, 1), (0.25, 0.85), (0.21, 0.75), (0, 0.7)]),
    "Facebook": ("F", 10, 0.10, [(0.15, 1.3), (0.12, 1.1), (0.10, 1), (0.07, 0.85), (0.05, 0.75), (0, 0.7)]),
}
V3_TABLES = {
    # 14.12.2026 (власник): факт 12–13.12 — обидва агенти прибирають IG 19% / FB 32% → стара шкала × 1,24 / × 1,48
    "Instagram": ("B", 19, 0.31, [(0.36, 1.3), (0.34, 1.1), (0.31, 1), (0.28, 0.85), (0.24, 0.75), (0, 0.7)]),
    "Facebook": ("F", 19, 0.12, [(0.18, 1.3), (0.15, 1.1), (0.12, 1), (0.09, 0.85), (0.06, 0.75), (0, 0.7)]),
}
SCALES = {2: (AGENT_FROM, V2_TABLES, COEF_COLS_V2, "агент «Ціна?»"),
          3: (DG_FROM, V3_TABLES, COEF_COLS_V3, "агенти «Ціна?» + «Хочу Догляд!»")}


def scale_version(d: date) -> int:
    return 3 if d >= DG_FROM else 2 if d >= AGENT_FROM else 1

# ─── Розмітка блоку менеджерки (рядки відносно початку блоку, 0-based) ─────────
BLOCK_H = 32
R_DATE, R_WD, R_NAME = 0, 1, 2
CH_ROW = {"Instagram": 3, "Facebook": 9, "Сайт": 15}     # рядок-заголовок каналу; далі +1..+5
TO, S, L, CONV, COEF = 1, 2, 3, 4, 5   # порядок як у жовтні: ТО → продажі → ліди (05.11)
R_TOTAL = 21
T_TO, T_S, T_REP, T_REP_PCT, T_ITEMS, T_PER_CHECK, T_AVG, T_3PCT, T_PAY = range(22, 31)

UAH = {"type": "NUMBER", "pattern": "#,##0 [$грн.];-#,##0 [$грн.];"}  # нулі порожніх днів не показуємо
INT = {"type": "NUMBER", "pattern": "#,##0;-#,##0;"}
PCT = {"type": "PERCENT", "pattern": "0.0%"}
DEC2 = {"type": "NUMBER", "pattern": "0.00"}
DEC1 = {"type": "NUMBER", "pattern": "#,##0.0"}


def tab_name(year, month):
    return f"{MONTHS[month]} {year % 100}"


def col(idx):  # 0-based → A1
    return SheetsClient._col_index_to_letter(idx)


def month_columns(year, month):
    """[(тип, день|номер_тижня)] для колонок E…: 7 днів пн–нд (порожні поза місяцем) + «Тиждень N»."""
    first = date(year, month, 1)
    nxt = date(year + month // 12, month % 12 + 1, 1)
    d = first - timedelta(days=first.weekday())
    cols, week = [], 0
    while d < nxt:
        week += 1
        for _ in range(7):
            cols.append(("day", d.day if d.month == month else None))
            d += timedelta(days=1)
        cols.append(("week", week))
    return cols


def channel_of_chat(chat):
    """Канал чату для лідів; None — не рахуємо як лід (TikTok, «косметолог онлайн», інші)."""
    owner, src = chat.get("ownerName"), chat.get("initialSource")
    if owner == IG_OWNER and src == "instagram":
        return "Instagram"
    if owner == FB_OWNER:
        return "Facebook"
    if owner in SITE_OWNERS:
        return "Сайт"
    return None


async def collect(day: date, exclude=(), order_day=None) -> dict:
    """{блок: {"Instagram": {L,S,TO}, …, "rep": n, "items": n}} лише для менеджерок із замовленнями дня.
    exclude — № замовлень, які не рахуємо (напр. покупки менеджерок для себе).
    order_day — {№: "YYYY-MM-DD"}: разово рахувати замовлення в указаний день (override mgr_order_day)."""
    s = SitniksClient()
    try:
        a = KIEV.localize(datetime(day.year, day.month, day.day))
        b = a + timedelta(days=1)
        skip = {str(n) for n in exclude}
        forced = {str(k): v for k, v in (order_day or {}).items()}
        # Замовлення з сайту рахуємо в день підтвердження (користувач 03.11), решту — в день створення
        # замовлення з mgr_order_day могли створити пізніше (напр. забули оформити) — тягнемо до +7 днів
        wide = await s.get_orders_exact(a - timedelta(days=SITE_LOOKBACK), b + timedelta(days=7) if forced else b)
        orders = [o for o in wide if str(o.get("orderNumber")) not in skip and (
            forced[str(o.get("orderNumber"))] == day.isoformat() if str(o.get("orderNumber")) in forced
            else confirm_day(o) == day if SITE_PREFIX in (o.get("managerComment") or "")
            else a <= datetime.fromisoformat(o["createdAt"].replace("Z", "+00:00")) < b)]
        chats = await s.get_all_chats(a.astimezone(pytz.utc), b.astimezone(pytz.utc), by_first_message=True)
        chat_of = {}
        for cid in {o.get("chatId") for o in orders if o.get("chatId")}:
            chat_of[cid] = await s.get_chat(cid)
            await asyncio.sleep(0.2)
        agent_only = await agent_only_chats(s, chats) if day >= AGENT_FROM else set()
    finally:
        await s.close()
    index = repeat_clients.load_index()
    res = defaultdict(lambda: {**{ch: {"L": 0, "S": 0, "TO": 0.0} for ch in CHANNELS}, "rep": 0, "items": 0})
    active = set()
    new_ids = set()
    chat_leads = defaultdict(lambda: {ch: 0 for ch in CHANNELS})
    for c in chats:
        new_ids.add(c["id"])
        m, ch = MANAGERS.get(c.get("assignedManagerName")), channel_of_chat(c)
        if m and ch and c["id"] not in agent_only:
            chat_leads[m][ch] += 1
    for m, by_ch in frozen_chat_leads(day, chat_leads).items():
        for ch, n in by_ch.items():
            res[m][ch]["L"] += n
    for o in orders:
        m = MANAGERS.get(((o.get("responsible") or {}).get("user") or {}).get("fullname"))
        if not m:
            continue
        active.add(m)
        cid = o.get("chatId")
        chat_ch = channel_of_chat(chat_of.get(cid) or {}) if cid else None
        if SITE_PREFIX in (o.get("managerComment") or ""):
            ch, lead = "Сайт", chat_ch == "Сайт" and cid not in new_ids
        elif chat_ch:
            ch, lead = chat_ch, cid not in new_ids or cid in agent_only
        else:  # без чату / «косметолог онлайн» / інші джерела — як замовлення Instagram
            ch, lead = "Instagram", True
        res[m][ch]["L"] += lead
        if is_countable_order(o):
            x = res[m][ch]
            x["S"] += 1
            x["TO"] += float(o.get("totalPriceDiscount") or 0)
            res[m]["rep"] += repeat_clients.is_repeat(o, index)
            res[m]["items"] += sum(int(p.get("quantity") or 1) for p in o.get("products") or [])
    return {m: res[m] for m in BLOCKS if m in active}


async def agent_only_chats(s, chats) -> set:
    """Нові чати дня, де на «ціна» відповів агент і клієнтка після його відповіді НЕ писала (на момент підрахунку).
    Джерело — price_agent_log (Supabase аналітики): sent_ok і sent_at; повідомлення клієнтки = sentBy == userId чату."""
    ids = [c["id"] for c in chats]
    if not ids:
        return set()
    from src.database.supabase_client import get_client
    rows = []
    for i in range(0, len(ids), 100):
        rows += get_client().table("price_agent_log").select("chat_id,sent_at,source").eq("sent_ok", True) \
            .in_("chat_id", ids[i:i + 100]).execute().data or []
    by_id = {c["id"]: c for c in chats}
    out, replied = set(), 0
    for r in rows:
        if not r.get("sent_at"):
            continue
        from dateutil.parser import isoparse
        sent = isoparse(r["sent_at"])
        uid = (by_id.get(r["chat_id"]) or {}).get("userId")
        msgs = await s.get_chat_messages(r["chat_id"])
        await asyncio.sleep(0.2)

        def from_client(m):
            return m.get("sentBy") == uid if uid and m.get("sentBy") else not (m.get("managerName") or "").strip()
        if any(from_client(m) and m.get("createdAt")
               and isoparse(m["createdAt"]) > sent + timedelta(seconds=5)
               for m in msgs):
            replied += 1
        else:
            out.add(r["chat_id"])
    print(f"  агент «Ціна?»: відповів у {len(rows)} нових чатах, клієнтка писала далі в {replied}, "
          f"не лід менеджерки — {len(out)}", flush=True)
    return out


def frozen_chat_leads(day: date, computed) -> dict:
    """Ліди з нових чатів дня: перший підрахунок зберігаємо у LEADS_FROZEN_PATH і далі беремо звідти.
    Ліди із замовлень з діючих чатів рахуються наживо (вони йдуть за відповідальною замовлення й враховують exclude)."""
    import json
    try:
        store = json.loads(LEADS_FROZEN_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        store = {}
    key = day.isoformat()
    if key not in store:
        store[key] = {m: dict(v) for m, v in computed.items()}
        LEADS_FROZEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        LEADS_FROZEN_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    return store[key]


def confirm_day(o: dict) -> date:
    """День підтвердження замовлення з сайту (виходить зі статусу «Новий» після оплати) — за київським часом.
    Історії статусів API не дає; доставку менеджерка оформлює саме при підтвердженні, тож беремо delivery.createdAt
    (перевірено 25.10–03.11 на 80 замовленнях). Без доставки (самовивіз) — день створення."""
    ts = (o.get("delivery") or {}).get("createdAt") or o.get("createdAt")
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(KIEV).date()


def _svc():
    return SheetsClient(settings.GOOGLE_SERVICE_ACCOUNT_FILE, SHEET_ID)._service.spreadsheets()


def has_channel_tab(day: date) -> bool:
    """Чи є вкладка місяця з новою розміткою по каналах (до листопада 2026 — старі вкладки, їх не чіпаємо)."""
    tab = tab_name(day.year, day.month)
    titles = [x["properties"]["title"] for x in
              _svc().get(spreadsheetId=SHEET_ID, fields="sheets.properties").execute()["sheets"]]
    if tab not in titles:
        return False
    b = _svc().values().get(spreadsheetId=SHEET_ID, range=f"'{tab}'!B{CH_ROW['Instagram'] + 1}").execute()
    return b.get("values") == [["Instagram"]]


def write(day: date, data: dict):
    """Пише значення дня в блоки менеджерок; менеджеркам без замовлень — очищає колонку дня."""
    svc = _svc()
    tab = tab_name(day.year, day.month)
    cols = month_columns(day.year, day.month)
    ci = 4 + next(i for i, (t, v) in enumerate(cols) if t == "day" and v == day.day)
    c = col(ci)
    first_col = svc.values().get(spreadsheetId=SHEET_ID, range=f"'{tab}'!A1:B{BLOCK_H * len(BLOCKS)}").execute()
    rows = first_col.get("values", [])
    names = [r[0] if r else "" for r in rows]
    upd = []
    for m in BLOCKS:
        if m not in names:
            raise RuntimeError(f"На вкладці «{tab}» немає блоку «{m}»")
        top = names.index(m) - R_NAME + 1  # 1-based рядок «Дата» блоку
        hdr = rows[top - 1 + CH_ROW["Instagram"]]
        if len(hdr) < 2 or hdr[1] != "Instagram":  # стара розмітка (до листопада 2026) — не пишемо
            raise RuntimeError(f"Вкладка «{tab}» не в розмітці по каналах")
        d = data.get(m)
        for ch in CHANNELS:
            r0 = top + CH_ROW[ch]
            for rel, v in ((TO, round(d[ch]["TO"], 2)), (S, d[ch]["S"]), (L, d[ch]["L"])) if d else \
                    ((TO, ""), (S, ""), (L, "")):
                upd.append({"range": f"'{tab}'!{c}{r0 + rel}", "values": [[v]]})
        upd.append({"range": f"'{tab}'!{c}{top + T_REP}", "values": [[d["rep"] if d else ""]]})
        upd.append({"range": f"'{tab}'!{c}{top + T_ITEMS}", "values": [[d["items"] if d else ""]]})
    svc.values().batchUpdate(spreadsheetId=SHEET_ID, body={"valueInputOption": "RAW", "data": upd}).execute()


# ─── Створення вкладки місяця ─────────────────────────────────────────────
def _rgb(h):
    h = h.lstrip("#")
    return {"red": int(h[0:2], 16) / 255, "green": int(h[2:4], 16) / 255, "blue": int(h[4:6], 16) / 255}


def _coef_formula(ch, conv_ref, l_ref, s_ref, ver=1):
    f, k, r0 = (SCALES[int(ver)][2] if int(ver) in SCALES else COEF_COLS)[ch]
    parts = ";".join(f"{conv_ref}>={MOTIVATION}!${f}${r};{MOTIVATION}!${k}${r}" for r in range(r0, r0 + 6))
    return f'=IF(OR(N({l_ref})>0;N({s_ref})>0);IFS({parts};TRUE;{MOTIVATION}!${k}${r0 + 5});"")'


def create_month(year, month):
    svc = _svc()
    tab = tab_name(year, month)
    meta = svc.get(spreadsheetId=SHEET_ID, fields="sheets.properties").execute()["sheets"]
    if any(x["properties"]["title"] == tab for x in meta):
        raise RuntimeError(f"Вкладка «{tab}» вже існує")
    cols = month_columns(year, month)
    ncols = 4 + len(cols)
    sid = svc.batchUpdate(spreadsheetId=SHEET_ID, body={"requests": [{"addSheet": {"properties": {
        "title": tab, "index": len(meta) - 2,  # перед «Мотивація»
        "gridProperties": {"rowCount": BLOCK_H * len(BLOCKS) + 5, "columnCount": ncols, "frozenColumnCount": 4}}}}]}
    ).execute()["replies"][0]["addSheet"]["properties"]["sheetId"]

    week_cols = [4 + i for i, (t, _) in enumerate(cols) if t == "week"]
    day_cols = [4 + i for i, (t, v) in enumerate(cols) if t == "day"]

    def week_range(wc):  # 7 денних колонок перед тижневою
        return f"{col(wc - 7)}{{r}}:{col(wc - 1)}{{r}}"

    rows = []
    for bi, m in enumerate(BLOCKS):
        top = bi * BLOCK_H + 1
        grid = [[""] * ncols for _ in range(BLOCK_H)]
        grid[R_DATE][0], grid[R_DATE][3] = "Дата", "Всього за місяць"
        grid[R_WD][0] = "День"
        grid[R_NAME][0] = m
        for i, (t, v) in enumerate(cols):
            if t == "day":
                grid[R_DATE][4 + i] = v or ""
                grid[R_WD][4 + i] = WEEKDAYS[i % 8]
            else:
                grid[R_DATE][4 + i] = f"Тиждень {v}"

        def R(rel):
            return top + rel

        def fill_sum(rel):  # тиждень = SUM днів, місяць = SUM тижнів
            for wc in week_cols:
                grid[rel][wc] = "=SUM(" + week_range(wc).format(r=R(rel)) + ")"
            grid[rel][3] = "=" + "+".join(f"{col(wc)}{R(rel)}" for wc in week_cols)

        for ch in CHANNELS:
            h = CH_ROW[ch]
            grid[h][1] = ch
            for rel, label in ((TO, "ТО, грн."), (S, "Продажі, к-сть"), (L, "Ліди, шт."),
                               (CONV, "Конверсія, %"), (COEF, "Коефіцієнт")):
                grid[h + rel][1] = label
            for rel in (L, S, TO):
                fill_sum(h + rel)
            for ci in [3] + day_cols + week_cols:
                c = col(ci)
                lr, sr = f"{c}{R(h + L)}", f"{c}{R(h + S)}"
                grid[h + CONV][ci] = f'=IF(N({lr})>0;{sr}/{lr};IF(N({sr})>0;1;""))'
            for ci in day_cols:
                c = col(ci)
                dn = cols[ci - 4][1]
                ver = scale_version(date(year, month, dn)) if dn else 1
                grid[h + COEF][ci] = _coef_formula(ch, f"{c}{R(h + CONV)}", f"{c}{R(h + L)}", f"{c}{R(h + S)}", ver)
        grid[R_TOTAL][1] = "Разом"
        for rel, label in ((T_TO, "ТО всього, грн."), (T_S, "Продажі всього, к-сть"),
                           (T_REP, "Продажі повторних, к-сть"), (T_REP_PCT, "% повторних продажів"),
                           (T_ITEMS, "Товарів/послуг, к-сть"), (T_PER_CHECK, "К-сть од. у чеку"),
                           (T_AVG, "Ср. чек, грн."), (T_3PCT, "3% від ТО, грн."),
                           (T_PAY, "Винагорода з коефіцієнтами, грн.")):
            grid[rel][1] = label
        for rel in (T_REP, T_ITEMS):
            fill_sum(rel)
        for ci in [3] + day_cols + week_cols:
            c = col(ci)
            grid[T_TO][ci] = "=" + "+".join(f"{c}{R(CH_ROW[ch] + TO)}" for ch in CHANNELS)
            grid[T_S][ci] = "=" + "+".join(f"{c}{R(CH_ROW[ch] + S)}" for ch in CHANNELS)
            s_ref = f"{c}{R(T_S)}"
            grid[T_REP_PCT][ci] = f'=IF(N({s_ref})>0;{c}{R(T_REP)}/{s_ref};"")'
            grid[T_PER_CHECK][ci] = f'=IF(N({s_ref})>0;{c}{R(T_ITEMS)}/{s_ref};"")'
            grid[T_AVG][ci] = f'=IF(N({s_ref})>0;{c}{R(T_TO)}/{s_ref};"")'
            grid[T_3PCT][ci] = f"={c}{R(T_TO)}*0,03"
        for ci in day_cols:
            c = col(ci)
            grid[T_PAY][ci] = "=0,03*(" + "+".join(
                f"{c}{R(CH_ROW[ch] + TO)}*N({c}{R(CH_ROW[ch] + COEF)})" for ch in CHANNELS) + ")"
        fill_sum(T_PAY)
        rows += grid
    svc.values().update(spreadsheetId=SHEET_ID, range=f"'{tab}'!A1", valueInputOption="USER_ENTERED",
                        body={"values": rows}).execute()

    # Оформлення в кольорах жовтня 2026 (погоджено 05.11)
    ORANGE, DARK, GREY, LIGHT, GREEN, PEACH = "#E69138", "#434343", "#D9D9D9", "#D9D9D9", "#00FF00", "#FCE5CD"
    thin = {"style": "SOLID", "width": 1, "color": _rgb("#000000")}
    req = []

    def rng(r1, r2, c1=0, c2=ncols):  # 0-based, r2/c2 виключно
        return {"sheetId": sid, "startRowIndex": r1, "endRowIndex": r2, "startColumnIndex": c1, "endColumnIndex": c2}

    def fmt(r, f, fields):
        req.append({"repeatCell": {"range": r, "cell": {"userEnteredFormat": f}, "fields": f"userEnteredFormat({fields})"}})

    fmt(rng(0, BLOCK_H * len(BLOCKS)), {"textFormat": {"fontFamily": "Arial", "fontSize": 10},
                                        "verticalAlignment": "MIDDLE"}, "textFormat,verticalAlignment")
    widths = [52, 100, 199, 110] + [84 if t == "day" else 95 for t, _ in cols]
    for i, w in enumerate(widths):
        req.append({"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": i,
                                                            "endIndex": i + 1}, "properties": {"pixelSize": w},
                                                  "fields": "pixelSize"}})
    for bi in range(len(BLOCKS)):
        t = bi * BLOCK_H
        white_bold = {"bold": True, "foregroundColor": _rgb("#FFFFFF")}
        fmt(rng(t, t + 2), {"backgroundColor": _rgb(ORANGE), "textFormat": {"bold": True},
                            "horizontalAlignment": "CENTER"}, "backgroundColor,textFormat,horizontalAlignment")
        fmt(rng(t, t + 1, 1, 3), {"backgroundColor": _rgb("#FFFFFF")}, "backgroundColor")
        fmt(rng(t + 1, t + 2, 1, 4), {"backgroundColor": _rgb("#FFFFFF")}, "backgroundColor")
        fmt(rng(t + R_NAME, t + R_NAME + 1, 0, 1), {"backgroundColor": _rgb(DARK),
                                                    "textFormat": {"bold": True, "foregroundColor": _rgb("#EFEFEF")}},
            "backgroundColor,textFormat")
        for r1, r2, c1 in ((t, t + 1, 3), (t + 1, t + 2, 4), (t + 3, t + R_TOTAL + 10, 1)):
            for b in ((0, 1), (c1, ncols)):
                req.append({"updateBorders": {"range": rng(r1, r2, *b), "top": thin, "bottom": thin, "left": thin,
                                              "right": thin, "innerHorizontal": thin, "innerVertical": thin}})
        fmt(rng(t + 3, t + R_TOTAL + 10, 3, ncols), {"horizontalAlignment": "CENTER"}, "horizontalAlignment")
        fmt(rng(t + 3, t + R_TOTAL + 10, 3, 4), {"backgroundColor": _rgb(DARK), "textFormat": white_bold},
            "backgroundColor,textFormat")
        for wc in week_cols:
            fmt(rng(t + 3, t + R_TOTAL + 10, wc, wc + 1), {"backgroundColor": _rgb(GREY)}, "backgroundColor")
        for h in list(CH_ROW.values()) + [R_TOTAL]:
            fmt(rng(t + h, t + h + 1, 1, ncols), {"backgroundColor": _rgb(LIGHT), "textFormat": {"bold": True}},
                "backgroundColor,textFormat")
        fmt(rng(t + 3, t + R_TOTAL + 10, 1, 3), {"textFormat": {"bold": True}}, "textFormat")
        for h in CH_ROW.values():
            for rel in (S, L):
                fmt(rng(t + h + rel, t + h + rel + 1, 3, ncols), {"numberFormat": INT}, "numberFormat")
            fmt(rng(t + h + TO, t + h + TO + 1, 3, ncols), {"numberFormat": UAH}, "numberFormat")
            fmt(rng(t + h + CONV, t + h + CONV + 1, 1, ncols), {"numberFormat": PCT, "backgroundColor": _rgb(GREEN),
                                                               "textFormat": {"bold": True}},
                "numberFormat,backgroundColor,textFormat.bold")
            fmt(rng(t + h + COEF, t + h + COEF + 1, 3, 4), {"backgroundColor": _rgb("#FFFFFF"),
                                                           "textFormat": {"bold": False}},
                "backgroundColor,textFormat.bold")
            fmt(rng(t + h + COEF, t + h + COEF + 1, 3, ncols), {"numberFormat": DEC2}, "numberFormat")
        for rel, nf in ((T_TO, UAH), (T_S, INT), (T_REP, INT), (T_REP_PCT, PCT), (T_ITEMS, INT),
                        (T_PER_CHECK, DEC1), (T_AVG, UAH), (T_3PCT, UAH), (T_PAY, UAH)):
            fmt(rng(t + rel, t + rel + 1, 3, ncols), {"numberFormat": nf}, "numberFormat")
        for rel in (T_REP_PCT, T_PER_CHECK, T_AVG):
            for dc in day_cols:
                fmt(rng(t + rel, t + rel + 1, dc, dc + 1), {"backgroundColor": _rgb(PEACH)}, "backgroundColor")
        fmt(rng(t + T_PAY, t + T_PAY + 1, 1, ncols), {"textFormat": {"bold": True}}, "textFormat.bold")
        for rel in range(3, R_TOTAL + 10):
            req.append({"mergeCells": {"range": rng(t + rel, t + rel + 1, 1, 3), "mergeType": "MERGE_ALL"}})
    svc.batchUpdate(spreadsheetId=SHEET_ID, body={"requests": req}).execute()
    print(f"Створено вкладку «{tab}» ({len(BLOCKS)} блоки, {len(day_cols)} денних колонок)")


def setup_motivation():
    """Таблиці Facebook (F1:H8) і Сайт (J1:L8) поруч із чинною таблицею Instagram (B1:D8)."""
    svc = _svc()
    data = []
    for ch, (c0, plan, rows) in NEW_TABLES.items():
        vals = [[f"Конверсія {ch}", "", ""], ["План", "Факт", "Коефіцієнт"]]
        vals += [[plan, th, k] for th, k in rows]
        data.append({"range": f"'{MOTIVATION}'!{c0}1", "values": vals})
    svc.values().batchUpdate(spreadsheetId=SHEET_ID,
                             body={"valueInputOption": "RAW", "data": data}).execute()
    sid = next(x["properties"]["sheetId"] for x in svc.get(spreadsheetId=SHEET_ID, fields="sheets.properties")
               .execute()["sheets"] if x["properties"]["title"] == MOTIVATION)
    req = []
    for c0, _, _ in NEW_TABLES.values():
        ci = ord(c0) - 65
        req.append({"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 2, "endRowIndex": 8,
                                             "startColumnIndex": ci, "endColumnIndex": ci + 2},
                                   "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0%"}}},
                                   "fields": "userEnteredFormat.numberFormat"}})
        req.append({"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 2,
                                             "startColumnIndex": ci, "endColumnIndex": ci + 3},
                                   "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                                   "fields": "userEnteredFormat.textFormat.bold"}})
    svc.batchUpdate(spreadsheetId=SHEET_ID, body={"requests": req}).execute()
    print("Таблиці Facebook і Сайт записано на «Мотивація»")


def setup_scale(ver, year=None, month=None):
    """Шкала версії ver (2 — «Ціна?», 3 — + «Хочу Догляд!») на «Мотивація» + переписує формули коефіцієнта IG/FB
    у вкладці місяця для днів цієї версії (раніші дні лишаються на своїй шкалі)."""
    since, tables, _, label = SCALES[ver]
    year, month = year or since.year, month or since.month
    svc = _svc()
    data = []
    for ch, (c0, r0, plan, rows) in tables.items():
        vals = [[f"{ch} з {since:%d.%m.%Y} ({label})", "", ""], ["План", "Факт", "Коефіцієнт"]]
        vals += [[plan, th, k] for th, k in rows]
        data.append({"range": f"'{MOTIVATION}'!{c0}{r0}", "values": vals})
    tab = tab_name(year, month)
    cols = month_columns(year, month)
    names = [r[0] if r else "" for r in svc.values().get(spreadsheetId=SHEET_ID,
                                                          range=f"'{tab}'!A1:A{BLOCK_H * len(BLOCKS)}").execute().get("values", [])]
    n = 0
    for m in BLOCKS:
        top = names.index(m) - R_NAME + 1
        for ch in ("Instagram", "Facebook"):
            h = top + CH_ROW[ch]
            for i, (t, dn) in enumerate(cols):
                if t != "day" or not dn or scale_version(date(year, month, dn)) != ver:
                    continue
                c = col(4 + i)
                n += 1
                data.append({"range": f"'{tab}'!{c}{h + COEF}", "values": [[_coef_formula(
                    ch, f"{c}{h + CONV}", f"{c}{h + L}", f"{c}{h + S}", ver)]]})
    svc.values().batchUpdate(spreadsheetId=SHEET_ID, body={"valueInputOption": "USER_ENTERED", "data": data}).execute()
    sid = next(x["properties"]["sheetId"] for x in svc.get(spreadsheetId=SHEET_ID, fields="sheets.properties")
               .execute()["sheets"] if x["properties"]["title"] == MOTIVATION)
    req = []
    for c0, r0, _, _ in tables.values():
        ci = ord(c0) - 65
        req.append({"repeatCell": {"range": {"sheetId": sid, "startRowIndex": r0 + 1, "endRowIndex": r0 + 7,
                                             "startColumnIndex": ci, "endColumnIndex": ci + 2},
                                   "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0%"}}},
                                   "fields": "userEnteredFormat.numberFormat"}})
        req.append({"repeatCell": {"range": {"sheetId": sid, "startRowIndex": r0 - 1, "endRowIndex": r0 + 1,
                                             "startColumnIndex": ci, "endColumnIndex": ci + 3},
                                   "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                                   "fields": "userEnteredFormat.textFormat.bold"}})
    svc.batchUpdate(spreadsheetId=SHEET_ID, body={"requests": req}).execute()
    print(f"Шкала v{ver} записана на «Мотивація»; у «{tab}» переписано {n} формул з {since:%d.%m}")


def show(day, data):
    print(f"Менеджерки {day:%d.%m}:")
    if not data:
        print("  немає замовлень")
    for m, d in data.items():
        parts = []
        for ch in CHANNELS:
            x = d[ch]
            cv = x["S"] / x["L"] * 100 if x["L"] else 0
            parts.append(f"{ch[:4]} {x['S']}/{x['L']} ({cv:.0f}%) {x['TO']:,.0f}".replace(",", " "))
        print(f"  {m:5} " + " · ".join(parts))


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["create"]:
        y, mth = map(int, args[1].split("-"))
        create_month(y, mth)
    elif args[:1] == ["motivation"]:
        setup_motivation()
    elif args[:1] in (["scale2"], ["scale3"]):
        setup_scale(int(args[0][-1]))
    else:
        d = date.fromisoformat(args[0])
        res = asyncio.run(collect(d))
        show(d, res)
        if "--write" in args:
            if not has_channel_tab(d):
                sys.exit(f"Немає вкладки «{tab_name(d.year, d.month)}» у розмітці по каналах (create {d:%Y-%m})")
            write(d, res)
            print("  записано")
