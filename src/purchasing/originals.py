"""Пакування Smart4Derma з таблиці «Оригінали» → журнал «Рахунки (авто)» → «Надходження» (15.12.2026).

ВИМКНЕНО 15.12.2026: джерело Smart4Derma — скрін замовлення закупівельниці (order_shot.py); разом вони подвоїли б надходження.
Звідси лишився в роботі catalog(). collect() більше ніхто не викликає.

Менеджерки вписують туди лише те, що треба замовити в постачальника (Дмитро 15.12). Тризначний код = артикул Smart4Derma
(рахунків з позиціями від них нема). Беремо тільки ЧЕРВОНІ клітинки (замовлено; біла = у постачальника не було, не замовили — Дмитро 15.12), з дати START.
Інші бренди вписані словами й приходять з рахунків — не беремо, щоб не подвоїти.
Розпив і замовлення «про запас» сюди не потрапляють — їх закупівельниця вносить вручну.

Ключ журналу: «Smart4Derma|ор-РРРР-ММ-ДД|код|+N». N — скільки додано; дописали день пізніше → новий рядок лише на різницю.
Запуск: PYTHONPATH=. python -m src.purchasing.originals [--dry]
"""
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime

from src.purchasing.stock_auto import KYIV, SPREADSHEET_ID

ORIGINALS_ID = os.getenv("ORIGINALS_SHEET_ID", "1iyz7sSUOozjhkys5geQ1AuaBnSIeRR8sIhnt8uRnZ5k")
START = "2026-12-15"  # раніше не беремо: інвентаризації ще не було
GROUP = "Smart4Derma"
TABS = ["Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень", "Липень", "Серпень", "Вересень",
        "Жовтень", "Листопад", "Грудень"]


def catalog():
    """Прайс-каталог S4D 10.2026: {артикул: «назва, обʼєм»}; «802-1», «408-1» — окремі артикули (інша фасовка), а не «1 шт»."""
    with open(os.path.join(os.path.dirname(__file__), "..", "..", "config", "s4d_catalog.json"), encoding="utf-8") as f:
        return json.load(f)


def parse_entry(text):
    """«524» / «524(2)» / «400 -2 шт.» / «734(3 шт)» / «802-1» → (артикул, к-сть); не код → None."""
    m = re.match(r"^\s*([3-8]\d\d(?:-1(?!\d|\s*шт))?)(?!\d)(.*)$", text or "", re.S)
    if not m or re.match(r"\s*(мл|ml|г\b|грн)", m.group(2), re.I):
        return None
    q = re.search(r"\(\s*(\d{1,2})\s*(?:шт\.?)?\s*\)|(\d{1,2})\s*шт", m.group(2))
    return m.group(1), int(q.group(1) or q.group(2)) if q else 1


def is_red(cell):
    c = cell.get("effectiveFormat", {}).get("backgroundColor", {})
    return c.get("red", 0) > 0.8 and c.get("green", 0) < 0.3 and c.get("blue", 0) < 0.3


def day_totals(grid, month, now):
    """Сітка вкладки (rowData.values) → {(дата, код): штук} по червоних клітинках."""
    out = defaultdict(int)
    val = lambda r, c: (r[c].get("formattedValue") or "").strip() if c < len(r) else ""
    if len(grid) < 2:
        return out
    year = now.year - (1 if month > now.month else 0)
    for c in range(0, max(len(r) for r in grid), 2):
        m = re.match(r"(\d\d)\.(\d\d)", val(grid[1], c) or val(grid[1], c + 1))
        if not m or int(m.group(2)) != month:
            continue
        for r in grid[2:]:
            e = parse_entry(val(r, c + 1))
            if e and is_red(r[c + 1]):
                out[(f"{year}-{m.group(2)}-{m.group(1)}", e[0])] += e[1]
    return out


def new_lines(totals, journal_keys, today):
    """Різниця між таблицею і вже записаним у журнал → [(дата, код, к-сть, ключ)]."""
    done = defaultdict(int)
    n = defaultdict(int)
    for k in journal_keys:
        m = re.match(rf"^{GROUP}\|ор-([\d-]+)\|(\d{{3}}(?:-1)?)\|\+(\d+)(?:#\d+)?$", str(k))
        if m:
            done[(m.group(1), m.group(2))] += int(m.group(3))
            n[(m.group(1), m.group(2))] += 1
    out = []
    for (d, code), q in sorted(totals.items()):
        add = q - done[(d, code)]
        if START <= d <= today and add > 0:
            out.append((d, code, add, f"{GROUP}|ор-{d}|{code}|+{add}#{n[(d, code)] + 1}"))
    return out


def collect(svc, now=None, dry=False):
    """Дописує в журнал нові пакування Smart4Derma. Повертає список рядків."""
    from src.purchasing.receipts import JOURNAL, MAPTAB, _get, ensure_tabs, read_map
    now = now or datetime.now(KYIV)
    totals = {}
    for month in {now.month, (now.month - 2) % 12 + 1}:
        try:
            g = svc.get(spreadsheetId=ORIGINALS_ID, ranges=[f"'{TABS[month - 1]}'!A1:BL300"],
                        fields="sheets.data.rowData.values(formattedValue,effectiveFormat.backgroundColor)").execute()
        except Exception as e:  # noqa — вкладки нового місяця може ще не бути
            print(f"[originals] {TABS[month - 1]}: {type(e).__name__}", flush=True)
            continue
        rows = g["sheets"][0]["data"][0].get("rowData", [])
        totals.update(day_totals([r.get("values", []) for r in rows], month, now))
    ensure_tabs(svc)
    keys = [r[0] for r in _get(svc, f"'{JOURNAL}'!J2:J20000") if r]
    new = new_lines(totals, keys, now.strftime("%Y-%m-%d"))
    if dry or not new:
        return new
    mapping = read_map(svc)
    cat = catalog()
    name = lambda code: cat.get(code) or mapping.get((GROUP, code), {}).get("name", "")
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    svc.values().append(
        spreadsheetId=SPREADSHEET_ID, range=f"'{JOURNAL}'!A1", valueInputOption="RAW", insertDataOption="INSERT_ROWS",
        body={"values": [[stamp, GROUP, "Оригінали", "", d, code, name(code), q, "", k] for d, code, q, k in new]}).execute()
    unknown = sorted({code for _, code, _, _ in new if code not in cat and (GROUP, code) not in mapping})
    if unknown:
        svc.values().append(
            spreadsheetId=SPREADSHEET_ID, range=f"'{MAPTAB}'!A1", valueInputOption="RAW", insertDataOption="INSERT_ROWS",
            body={"values": [[GROUP, c, "", "", "", "новий", "з таблиці «Оригінали»"] for c in unknown]}).execute()
    return new


if __name__ == "__main__":
    from src.purchasing.receipts import _svc
    for x in collect(_svc(), dry="--dry" in sys.argv):
        print(x)
