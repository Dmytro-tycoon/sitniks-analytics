"""Жовте виділення товарів-локомотивів у «Закуп 9 та 30» (власник 18.12.2026).

Щоночі наприкінці stock_auto (04:40), після розрахунку продажів товарів о 03:00. Список той самий, що на дашборді.
Фарбуємо лише A:D (№, товар, код, одиниця) і лише рядки без кольору; знімаємо лише свій жовтий.
Інші кольори, поставлені вручну, не чіпаємо. Немає свіжих даних → нічого не міняємо.

Запуск: PYTHONPATH=. python -m src.purchasing.loco_colors [--dry]
"""
import re
import sys
from datetime import date, datetime, timedelta

from src.purchasing.stock_auto import KYIV, SPREADSHEET_ID, _creds

TAB = "Закуп 9 та 30"
YELLOW = {"red": 1, "green": .898, "blue": .4}
WHITE = {"red": 1, "green": 1, "blue": 1}
COLS = 4
STALE_DAYS = 5
CODE = re.compile(r"^[A-Z][A-Z0-9]{0,5}-\d+")


def _same(a, b) -> bool:
    """Google повертає колір з округленням (.898 → .894), тому порівнюємо з допуском."""
    return all(abs((a or {}).get(k, 0) - (b or {}).get(k, 0)) < .012 for k in ("red", "green", "blue"))


def plan(rows: list, keys: set) -> tuple:
    """rows: [(індекс, код, назва, [колір A..D або None])] → (пофарбувати, зняти, лишили ручний колір)."""
    from src.satisfaction.daily import product_base
    on, off, manual = [], [], []
    for i, code, title, colors in rows:
        if not CODE.match(code or ""):
            continue
        ours = [c is not None and _same(c, YELLOW) for c in colors]
        empty = [c is None or _same(c, WHITE) for c in colors]
        if product_base(code, title) in keys:
            if not all(o or e for o, e in zip(ours, empty)):
                manual.append(i)
            elif not all(ours):
                on.append(i)
        elif all(ours):
            off.append(i)
    return on, off, manual


def read_rows(svc) -> tuple:
    sh = svc.get(spreadsheetId=SPREADSHEET_ID, ranges=[f"'{TAB}'!A1:D"],
                 fields="sheets(properties.sheetId,data.rowData.values(formattedValue,userEnteredFormat.backgroundColor))").execute()["sheets"][0]
    out = []
    for i, r in enumerate(sh["data"][0].get("rowData", [])):
        v = (r.get("values") or []) + [{}] * COLS
        out.append((i, v[2].get("formattedValue", "").strip(), v[1].get("formattedValue", ""),
                    [(c.get("userEnteredFormat") or {}).get("backgroundColor") for c in v[:COLS]]))
    return sh["properties"]["sheetId"], out


def update(svc, dry: bool = False, today: date = None) -> tuple:
    from src.dashboard.data import fetch_products, locomotives
    today = today or datetime.now(KYIV).date()
    loco = locomotives(fetch_products(today))
    if not loco or not loco["items"] or (today - loco["end"]).days > STALE_DAYS:
        print("[loco_colors] немає свіжих даних про продажі товарів, кольори не змінюю", flush=True)
        return [], [], []
    sheet_id, rows = read_rows(svc)
    on, off, manual = plan(rows, {x["key"] for x in loco["items"]})
    req = [{"repeatCell": {"range": {"sheetId": sheet_id, "startRowIndex": i, "endRowIndex": i + 1, "startColumnIndex": 0, "endColumnIndex": COLS},
                           "cell": {"userEnteredFormat": {"backgroundColor": color}}, "fields": "userEnteredFormat.backgroundColor"}}
           for ids, color in ((on, YELLOW), (off, WHITE)) for i in ids]
    if req and not dry:
        svc.batchUpdate(spreadsheetId=SPREADSHEET_ID, body={"requests": req}).execute()
    print(f"[loco_colors] локомотивів {len(loco['items'])}: пофарбовано {len(on)}, знято {len(off)}, ручний колір {len(manual)}", flush=True)
    return on, off, manual


if __name__ == "__main__":
    from googleapiclient.discovery import build
    print(update(build("sheets", "v4", credentials=_creds(), cache_discovery=False).spreadsheets(), dry="--dry" in sys.argv))
