"""
Google Sheets writer для сум замовлень по рекламних постах.

Схема таблиці (лист "Інстаграм" у Sheet ID = ADS_SHEET_ID):
    A: Реклама (adTitle)
    B..F: Кабінет · Статус · Сигнал · ROAS 7 днів · ROAS 30 днів
          (з 17.11.2026; пише scripts/ad_chat_value.py, цей модуль їх не чіпає)
    G: Всього ₴ (формула =SUM(H{row}:ACU{row}))
    H: Січень (label)
    I..AM: 01.01, 02.01, ..., 31.01
    AN: Лютий (label)
    ...
    12 місяців × 32 колонки (1 label + 31 дат) = 384 колонки на рік: 2026 — H..OA, 2027 — OB..ACU
    (праворуч від грудня 2026, власник 02.01.2027). Разом 7 + 2×384 = 775.

Для кожного дня cron-job (з ads_bot):
    1. Отримує суми по adTitle зі свіжого build_ad_report(exclude_reported=False)
    2. Для кожної нової реклами — додає новий рядок у кінці
    3. Для кожної існуючої реклами — оновлює клітинку [row × col_for_date]
    4. Оновлює формулу в B{row}
"""
import base64
import json
import logging
import os
from datetime import date, datetime, timedelta
from typing import Dict, Optional, Tuple

import pytz
from google.oauth2 import service_account
from googleapiclient.discovery import build

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
KIEV_TZ = pytz.timezone("Europe/Kiev")

MONTHS_UA = [
    "Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень",
    "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень",
]

SHEET_NAME = "Інстаграм"
YEAR = 2026  # перший рік сітки
YEARS = 2    # 2026 і 2027; для 2028 — збільшити й дописати шапку в обох вкладках

# Колонки: A=1(Реклама), B..F = META_COLS, G=7(Всього), далі 12*(1 label + 31 дат)
META_COLS = ["Кабінет", "Статус", "Сигнал", "Окупність 7 днів", "Окупність 30 днів"]
TOTAL_COL = 2 + len(META_COLS)            # = 7 → "G"
TOTAL_COL_LETTER = "G"
FIRST_GRID_COL_LETTER = "H"               # «Січень» (мітка місяця)
LAST_COL_INDEX = TOTAL_COL + YEARS * 12 * 32  # = 775
TOTAL_FORMULA_END_COL = "ACU"             # = col_letter(775)


def col_letter(n: int) -> str:
    """1 → 'A', 26 → 'Z', 27 → 'AA', 391 → 'OA'."""
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def col_for_date(d: date) -> int:
    """1-based col для конкретної дати. 01.01.2026 → 9 (I), 01.02.2026 → 41, 31.12.2026 → 391, 01.01.2027 → 393."""
    if not YEAR <= d.year < YEAR + YEARS:
        raise ValueError(f"{d:%d.%m.%Y}: у сітці «Ефективність реклами 2» лише {YEAR}–{YEAR + YEARS - 1}")
    return TOTAL_COL + 1 + ((d.year - YEAR) * 12 + d.month - 1) * 32 + d.day


class DateColumnMismatch(RuntimeError):
    """Заголовок у стовпці дати не збігається з датою — розмітку зсунуто (напр. видалили колонку «31.11»)."""


def verify_date_columns(service, spreadsheet_id: str, tab: str, dates, shift: int = 0) -> None:
    """Перед записом/читанням за позицією col_for_date звіряє підпис у рядку 1 з датою.
    Порожні службові колонки «31.11» тощо видаляти не можна — інакше зсуваються всі наступні дні (05.12.2026)."""
    row = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id, range=f"'{tab}'!A1:{col_letter(LAST_COL_INDEX)}1",
    ).execute().get("values", [[]])
    row = row[0] if row else []
    bad = []
    for d in dates:
        c = col_for_date(d) - shift
        got = str(row[c - 1]).strip() if c - 1 < len(row) else ""
        try:
            dd, mm = (int(x) for x in got.split(".")[:2])
            ok = (dd, mm) == (d.day, d.month)
        except ValueError:
            ok = False
        if not ok:
            bad.append(f"{d:%d.%m} → {col_letter(c)}1 = «{got}»")
    if bad:
        raise DateColumnMismatch(
            f"«{tab}»: заголовки дат не на своїх місцях ({'; '.join(bad)}). "
            "Ймовірно, видалено/вставлено колонку — виправте розмітку, нічого не записано.")


def _get_service():
    b64 = os.getenv("GOOGLE_SERVICE_ACCOUNT_B64", "")
    if b64:
        info = json.loads(base64.b64decode(b64).decode("utf-8"))
        creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    else:
        path = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "google-service-account.json")
        creds = service_account.Credentials.from_service_account_file(path, scopes=SCOPES)
    return build("sheets", "v4", credentials=creds)


class AdsSumsSheet:
    def __init__(self, spreadsheet_id: str, sheet_name: str = SHEET_NAME):
        self.spreadsheet_id = spreadsheet_id
        self.sheet_name = sheet_name
        self.service = _get_service()

    # ----- Ініціалізація / структура -----

    def _get_sheet_id_and_size(self) -> tuple:
        """Повертає (sheetId, rowCount, colCount) для self.sheet_name."""
        meta = self.service.spreadsheets().get(spreadsheetId=self.spreadsheet_id).execute()
        for sh in meta.get("sheets", []):
            p = sh.get("properties", {})
            if p.get("title") == self.sheet_name:
                gp = p.get("gridProperties", {})
                return p.get("sheetId"), gp.get("rowCount", 1000), gp.get("columnCount", 26)
        raise RuntimeError(f"Sheet {self.sheet_name!r} not found in spreadsheet")

    def ensure_capacity(self):
        """Розширює лист до потрібної к-сті колонок (775)."""
        sheet_id, rows, cols = self._get_sheet_id_and_size()
        if cols >= LAST_COL_INDEX:
            return
        self.service.spreadsheets().batchUpdate(
            spreadsheetId=self.spreadsheet_id,
            body={
                "requests": [{
                    "appendDimension": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "length": LAST_COL_INDEX - cols,
                    }
                }]
            },
        ).execute()
        logger.info(f"[ads_sheet] expanded to {LAST_COL_INDEX} cols")

    def ensure_header(self):
        """Заповнює заголовок (row 1), якщо порожній або неправильний."""
        # Читаємо A1
        r = self.service.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id,
            range=f"{self.sheet_name}!A1:{TOTAL_COL_LETTER}1",
        ).execute()
        current = r.get("values", [[]])[0] if r.get("values") else []
        if current and current[0] == "Реклама" and "Всього ₴" in current[1:TOTAL_COL]:
            return  # вже готово (нова розмітка — G, стара — B)

        header = ["Реклама"] + META_COLS + ["Всього ₴"]
        for y in range(YEAR, YEAR + YEARS):
            for m in range(1, 13):
                header.append(MONTHS_UA[m - 1] if y == YEAR else f"{MONTHS_UA[m - 1]} {y}")
                for day in range(1, 32):
                    header.append(f"{day:02d}.{m:02d}")

        self.service.spreadsheets().values().update(
            spreadsheetId=self.spreadsheet_id,
            range=f"{self.sheet_name}!A1:{col_letter(len(header))}1",
            valueInputOption="USER_ENTERED",
            body={"values": [header]},
        ).execute()
        logger.info("[ads_sheet] header written")

    # ----- Основна логіка -----

    def _read_ad_rows(self) -> Dict[str, int]:
        """Читає col A (від row 2), повертає {adTitle: row_number}."""
        r = self.service.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id,
            range=f"{self.sheet_name}!A2:A5000",
        ).execute()
        rows = r.get("values", [])
        return {r[0]: i + 2 for i, r in enumerate(rows) if r and r[0]}

    def _append_ads(self, ad_titles: list) -> Dict[str, int]:
        """Додає нові рядки в кінець, повертає {adTitle: row_number}."""
        if not ad_titles:
            return {}
        existing = self._read_ad_rows()
        next_row = max(existing.values(), default=1) + 1
        values = [[t] for t in ad_titles]
        self.service.spreadsheets().values().update(
            spreadsheetId=self.spreadsheet_id,
            range=f"{self.sheet_name}!A{next_row}:A{next_row + len(ad_titles) - 1}",
            valueInputOption="USER_ENTERED",
            body={"values": values},
        ).execute()
        return {t: next_row + i for i, t in enumerate(ad_titles)}

    def write_day(self, target_date: date, sums_by_ad: Dict[str, float]):
        """
        Основний метод: пише суми по кожній рекламі в клітинку [row × col(target_date)].

        sums_by_ad: {adTitle: сума ₴}
        Якщо реклами ще нема в таблиці — додає новий рядок.
        Оновлює також формулу в B{row}.

        ВАЖЛИВО: якщо у клітинці цього дня для реклами, якої немає у sums_by_ad,
        уже було значення (напр. після reattribute атрибуція змінилась) — воно
        обнуляється, щоб уникнути "дублювань" по датах.
        """
        self.ensure_capacity()
        self.ensure_header()

        row_map = self._read_ad_rows()
        new_titles = [t for t in sums_by_ad if t not in row_map]
        if new_titles:
            new_rows = self._append_ads(new_titles)
            row_map.update(new_rows)

        # Розмітка визначається за заголовком: «Всього ₴» у G (нова, з 17.11) або в B (стара).
        hdr = self.service.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id, range=f"{self.sheet_name}!A1:{TOTAL_COL_LETTER}1",
        ).execute().get("values", [[]])[0]
        shift = 0 if (len(hdr) >= TOTAL_COL and hdr[TOTAL_COL - 1] == "Всього ₴") else len(META_COLS)
        total_letter = col_letter(TOTAL_COL - shift)
        grid_first, grid_last = col_letter(TOTAL_COL + 1 - shift), col_letter(LAST_COL_INDEX - shift)

        verify_date_columns(self.service, self.spreadsheet_id, self.sheet_name, [target_date], shift)
        col_idx = col_for_date(target_date) - shift
        col_str = col_letter(col_idx)

        # 1. Читаємо поточні значення в стовпці цієї дати — щоб знайти реклами,
        # у яких було значення, але у свіжому звіті їх нема (треба очистити)
        current = self.service.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id,
            range=f"{self.sheet_name}!{col_str}2:{col_str}5000",
        ).execute().get("values", [])

        updates = []
        touched_rows = set()

        # 2. Пишемо нові суми (upsert)
        for title, amount in sums_by_ad.items():
            row = row_map[title]
            updates.append({
                "range": f"{self.sheet_name}!{col_str}{row}",
                "values": [[round(float(amount), 2)]],
            })
            touched_rows.add(row)

        # 3. Очищаємо реклами, які мали значення (в т.ч. 0), але у свіжому звіті їх нема
        cleared = 0
        for i, cell in enumerate(current):
            row = i + 2
            if row in touched_rows:
                continue
            v = cell[0] if cell else ""
            try:
                # чистимо й нулі — інакше лишається "0" від замовлень, що випали за статусом
                if v != "":
                    float(str(v).replace(",", "."))  # лише числа, текст не чіпаємо
                    updates.append({
                        "range": f"{self.sheet_name}!{col_str}{row}",
                        "values": [[""]],
                    })
                    cleared += 1
            except (ValueError, TypeError):
                continue

        # 4. Оновлюємо формулу "Всього" для всіх торкнутих рядків
        for title in sums_by_ad:
            row = row_map[title]
            updates.append({
                "range": f"{self.sheet_name}!{total_letter}{row}",
                "values": [[f"=SUM({grid_first}{row}:{grid_last}{row})"]],
            })

        if not updates:
            logger.info(f"[ads_sheet] {target_date}: nothing to update")
            return

        self.service.spreadsheets().values().batchUpdate(
            spreadsheetId=self.spreadsheet_id,
            body={"valueInputOption": "USER_ENTERED", "data": updates},
        ).execute()
        logger.info(
            f"[ads_sheet] {target_date}: wrote {len(sums_by_ad)} ads to col {col_str}, "
            f"cleared {cleared} stale cells"
        )


async def _fetch_current_order_state(target_date: date) -> Tuple[set, set, Dict]:
    """
    Поточний стан замовлень навколо target_date у Sitniks:
      - ID замовлень, створених саме в київську добу target_date;
      - ID, які не йдуть в «Інстаграм»: неврахований статус або оформлені через
        сайт (ті — в «Сайт");
      - актуальні суми {order_id: totalPriceDiscount} — менеджер може змінити
        замовлення вже після ранкового звіту, а в БД лишається стара сума.
    """
    from src.analyzer.order_status import is_countable_order
    from src.analyzer.site_orders import is_site_order
    from src.sitniks.client import SitniksClient

    day_start = KIEV_TZ.localize(datetime(target_date.year, target_date.month, target_date.day))
    day_end = day_start + timedelta(days=1)
    sitniks = SitniksClient()
    try:
        orders = await sitniks.get_orders_exact(day_start - timedelta(days=1), day_end + timedelta(days=1))
    finally:
        await sitniks.close()
    day_ids = {
        o.get("id") for o in orders
        if day_start <= datetime.fromisoformat(o["createdAt"].replace("Z", "+00:00")) < day_end
    }
    excluded = {o.get("id") for o in orders if not is_countable_order(o) or is_site_order(o)}
    amounts = {}
    for o in orders:
        amount = o.get("totalPriceDiscount")
        if amount is None:
            amount = o.get("totalPrice")
        if amount is not None:
            amounts[o.get("id")] = float(amount)
    return day_ids, excluded, amounts


# ----- Публічна функція для cron -----

async def write_daily_sums_to_sheet(target_date: Optional[date] = None,
                                     fallback_to_sitniks: bool = True) -> Dict:
    """
    Пише суми по рекламах у Google Sheet за target_date.

    Порядок:
    1. Спробувати прочитати готові суми з reported_ad_orders (миттєво).
       Якщо колонка sum_uah заповнена — використовуємо.
    2. Якщо БД порожня для цього дня (нема записів) або суми nul —
       fallback: build_ad_report з Sitniks (повільно, 5–10 хв).

    Стара атрибуція (is_stale=true) додається до NO_AD_LABEL, як і раніше.

    День — календарна київська доба. Замовлення з неврахованими статусами
    (order_status.py) не рахуються, а суми беруться актуальні — статус і суму перевіряємо в Sitniks на момент запису (у БД він
    не зберігається і може змінитися після звіту). Замовлення з сайту теж
    відкидаються — вони йдуть лише в «Сайт".
    """
    from src.analyzer.ad_analytics import NO_AD_LABEL
    from src.database.supabase_client import get_client
    from src.config import settings

    sheet_id = os.getenv("ADS_SHEET_ID") or getattr(settings, "ADS_SHEET_ID", "")
    if not sheet_id:
        print("[ads_sheet] ADS_SHEET_ID не задано — пропускаю запис у таблицю")
        return {"skipped": True}

    if target_date is None:
        target_date = (datetime.now(KIEV_TZ) - timedelta(days=1)).date()

    # 1. Спроба прочитати з БД. order_date у БД = createdAt[:10] (UTC), тож
    # нічні замовлення київської доби (00:00–03:00) лежать під попередньою датою
    date_iso = target_date.isoformat()
    prev_iso = (target_date - timedelta(days=1)).isoformat()
    res = get_client().table("reported_ad_orders") \
        .select("order_id, order_date, ad_title, sum_uah, is_stale") \
        .in_("order_date", [prev_iso, date_iso]) \
        .execute()
    db_rows = res.data or []
    have_sums = any(r.get("sum_uah") is not None for r in db_rows if r.get("order_date") == date_iso)

    sums: Dict[str, float] = {}
    source = None

    if db_rows and have_sums:
        # Побудова сум з БД (миттєво): лише київська доба, без неврахованих статусів і сайт-замовлень
        # Замовлення, яких уже нема в Sitniks (видалені), теж відкидаються
        day_ids, excluded_ids, current_amounts = await _fetch_current_order_state(target_date)
        db_rows = [r for r in db_rows if r.get("order_id") in day_ids]
        excluded_count = sum(1 for r in db_rows if r.get("order_id") in excluded_ids)
        db_rows = [r for r in db_rows if r.get("order_id") not in excluded_ids]
        stale_total = 0.0
        for r in db_rows:
            # актуальна сума з Sitniks, а не знімок з БД на час звіту
            amount = current_amounts.get(r.get("order_id"), float(r.get("sum_uah") or 0))
            if r.get("is_stale"):
                stale_total += amount
            else:
                title = r.get("ad_title") or NO_AD_LABEL
                sums[title] = sums.get(title, 0) + amount
        if stale_total:
            sums[NO_AD_LABEL] = sums.get(NO_AD_LABEL, 0) + stale_total
        source = (f"db ({len(db_rows)} orders, {excluded_count} excluded (status/site), "
                  f"{stale_total:.0f} stale merged)")
        stale_added = stale_total
    elif fallback_to_sitniks:
        # 2. Fallback на Sitniks
        from src.analyzer.ad_analytics import build_ad_report
        date_from = KIEV_TZ.localize(datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0))
        date_to = date_from + timedelta(days=1)
        report = await build_ad_report(date_from, date_to, countable_only=True)
        sums = dict(report.get("sums", {}))
        stale_added = float(report.get("stale_total_sum", 0) or 0)
        if stale_added:
            sums[NO_AD_LABEL] = sums.get(NO_AD_LABEL, 0) + stale_added
        source = "sitniks (db empty)"
    else:
        print(f"[ads_sheet] {target_date}: db empty and fallback disabled")
        return {"skipped": True, "reason": "no data"}

    sheet = AdsSumsSheet(sheet_id)
    sheet.write_day(target_date, sums)

    return {
        "date": target_date.isoformat(),
        "source": source,
        "ads_written": len(sums),
        "total_sum": sum(sums.values()),
        "stale_added_to_direct": stale_added,
    }


# ─── Website orders sheet ──────────────────────────────────────────────────

WEBSITE_SHEET_NAME = "Сайт"


async def write_website_daily_sums_to_sheet(target_date: Optional[date] = None) -> Dict:
    """
    Пише суми по сайт-замовленнях у окремий лист "Сайт".

    Джерело: Sitniks orders з коментарем "Сайт skin-one.com.ua" (реальні
    оформлені замовлення з реальними totalPriceDiscount). Реклама парситься
    з `Реклама: ...` у коментарі.
    """
    from src.config import settings
    from src.analyzer.site_orders import fetch_site_orders_for_date, group_by_ad_label

    sheet_id = os.getenv("ADS_SHEET_ID") or getattr(settings, "ADS_SHEET_ID", "")
    if not sheet_id:
        print("[website_sheet] ADS_SHEET_ID не задано — пропускаю")
        return {"skipped": True}

    if target_date is None:
        target_date = (datetime.now(KIEV_TZ) - timedelta(days=1)).date()

    site_orders = await fetch_site_orders_for_date(target_date)
    sums, _ = group_by_ad_label(site_orders)

    sheet = AdsSumsSheet(sheet_id, sheet_name=WEBSITE_SHEET_NAME)
    sheet.write_day(target_date, sums)

    return {
        "date": target_date.isoformat(),
        "sheet": WEBSITE_SHEET_NAME,
        "orders": len(site_orders),
        "ads_written": len(sums),
        "total_sum": sum(sums.values()),
    }
