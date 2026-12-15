"""Автонадходження з рахунків постачальників (13.12.2026).

Джерело: група Telegram «Skin.One. Розрахунки з постачальниками» — бот закупівель (stock_bot) бачить
посилання KeyCRM (Usolab / as-cosm / Aboutskin), renew.bitrix24 і файли PDF/XLS (AG Skin, Renew…), у групі мовчить.

Таблиця «Закуп товару»:
  • «Рахунки (авто)» — журнал усіх позицій розібраних рахунків (історія закупівель; дубль № рахунку не пишемо).
  • «Артикули постачальників» — відповідність артикул → код ТОП-50 + множник (мл в 1 шт для розпиву, шт для пакування).
    Рядки зі статусом «так» — у роботі; «перевірити» / «ні» — ні. Нові артикули бот дописує сам (статус «новий»).
  • «Надходження» — бот дописує рядки для позицій з відповідністю «так»; ключ у колонці J (без дублів).
    Дата = дата рахунку / замовлення + LEAD_DAYS (Дмитро 15.12: посилки йдуть мінімум 2 дні); закупівельниця може виправити.
  Smart4Derma, Hubislab: зі скріна замовлення в тій самій групі (order_shot.py), не з PDF (MANUAL_GROUPS).

sync() перечитує журнал і дописує в «Надходження» те, чого ще нема (напр. після підтвердження нового артикула).
Запуск вручну: PYTHONPATH=. python -m src.purchasing.receipts sync [--dry]
"""
import hashlib
import logging
import re
import sys
from datetime import datetime, timedelta

from googleapiclient.discovery import build

from src.purchasing import invoice_parse
from src.purchasing.stock_auto import SPREADSHEET_ID, RECEIPTS, _creds

log = logging.getLogger("receipts")

JOURNAL = "Рахунки (авто)"
MAPTAB = "Артикули постачальників"
JOURNAL_HDR = ["Дата повідомлення", "Постачальник", "Документ", "№", "Дата документа", "Артикул", "Назва",
               "Кількість", "Сума, ₴", "Ключ"]
MAP_HDR = ["Постачальник", "Артикул", "Назва в рахунку", "Код ТОП-50", "Множник (мл в 1 шт для розпиву / шт)",
           "Статус (так / перевірити / ні / новий)", "Коментар"]
URL_RE = re.compile(r"https?://(?:keycrm\.s3[^\s]+|renew\.bitrix24\.eu/pub/[^\s]+|b2b\.starlit-group\.ua/api/orders/invoices/[^\s]+)")
LEAD_DAYS = 2
MANUAL_GROUPS = {"Smart4Derma", "Hubislab"}
TARA = r"Мілліформ|МІЛЛІФОРМ|МАНЮК|ЯКУБОВСЬК|ПОПЕЛЬ|Вімекс|АНФ"


def supplier_group(doc, store=None):
    sup = doc.get("supplier") or ""
    names = " ".join(i["name"] for i in doc.get("items", [])[:5])
    if re.search(TARA, sup, re.I) or re.search(r"Баночка|Банка пласт|Флакон|Піпетка|Шпатель", names):
        return "тара"
    if store in ("ab-cosm", "aboutskintm", "ascompany", "usolab-ua") or "ЕБАУТ" in sup:
        return "Usolab / as-cosm"
    if store == "renew" or "Бережнова" in sup or "Скакунов" in sup:
        return "Renew"
    if re.search(r"КОВАЛЬЧУК", sup, re.I) or re.match(r"AG ", names):
        return "AG Skin"
    if re.search(r"\bCU\b|CU:|Clean-Up|CUSKIN", names):
        return "CUSKIN"
    if re.search(r"Гончаренко|Криворучко|Максименко", sup) or "Hubislab" in names:
        return "Hubislab"
    if re.search(r"Smart4|S4D|НАССАР", sup + names, re.I):
        return "Smart4Derma"
    if "Богомол" in sup:
        return "Holy Land"
    if re.search(r"КР Б|КР БРЕНДС", sup):
        return "КР БРЕНДС"
    return re.sub(r"(ФІЗИЧНА ОСОБА-ПІДПРИЄМЕЦЬ|Фізична особа - підприємець|ФОП)\s*\"?", "", sup).strip()[:40] or "інше"


def store_of(url):
    if not url:
        return None
    m = re.search(r"storage/([\w-]+)/", url)
    if m:
        return m.group(1)
    if "bitrix" in url:
        return "renew"
    if "starlit" in url:
        return "starlit"
    return None


def art_key(item):
    """Артикул позиції; без артикула — назва (обрізана)."""
    return (item.get("sku") or "").strip() or re.sub(r"\s+", " ", item.get("name", "")).strip()[:60]


def _svc():
    return build("sheets", "v4", credentials=_creds(), cache_discovery=False).spreadsheets()


def _get(svc, rng, render="FORMATTED_VALUE"):
    return svc.values().get(spreadsheetId=SPREADSHEET_ID, range=rng, valueRenderOption=render).execute().get("values", [])


def ensure_tabs(svc):
    meta = svc.get(spreadsheetId=SPREADSHEET_ID, fields="sheets(properties(title,sheetId))").execute()
    have = {s["properties"]["title"] for s in meta["sheets"]}
    reqs = [{"addSheet": {"properties": {"title": t, "gridProperties": {"frozenRowCount": 1}}}}
            for t in (JOURNAL, MAPTAB) if t not in have]
    if reqs:
        svc.batchUpdate(spreadsheetId=SPREADSHEET_ID, body={"requests": reqs}).execute()
        svc.values().batchUpdate(spreadsheetId=SPREADSHEET_ID, body={"valueInputOption": "RAW", "data": [
            {"range": f"'{JOURNAL}'!A1:J1", "values": [JOURNAL_HDR]},
            {"range": f"'{MAPTAB}'!A1:G1", "values": [MAP_HDR]},
            {"range": f"'{RECEIPTS}'!J1", "values": [["Ключ (авто, не змінювати)"]]},
        ]}).execute()


def read_map(svc):
    """{(група, артикул): {code, mult, status, row}}"""
    out = {}
    for i, r in enumerate(_get(svc, f"'{MAPTAB}'!A2:G3000", "UNFORMATTED_VALUE"), start=2):
        r = list(r) + [""] * (7 - len(r))
        if not r[1]:
            continue
        mult = r[4]
        if isinstance(mult, str):
            mult = invoice_parse.num(mult)
        out[(str(r[0]).strip(), str(r[1]).strip())] = {
            "code": str(r[3]).strip(), "mult": mult or 1, "status": str(r[5]).strip().lower(), "row": i, "name": r[2]}
    return out


def doc_key(group, doc, filename):
    if doc.get("number"):
        return f"{group}|{doc['number']}"
    return f"{group}|{filename}|{hashlib.md5(doc.get('text', '').encode()).hexdigest()[:8]}"


def journal_rows(group, doc, msg_dt, dkey):
    """Позиції документа, згруповані за артикулом."""
    agg = {}
    for it in doc.get("items", []):
        if not it.get("qty"):
            continue
        a = art_key(it)
        x = agg.setdefault(a, {"name": it["name"], "qty": 0.0, "sum": 0.0})
        x["qty"] += it["qty"]
        x["sum"] += it.get("sum") or 0
    return [[msg_dt, group, doc.get("kind", ""), doc.get("number", ""), doc.get("date") or msg_dt[:10], a, x["name"][:150],
             x["qty"], round(x["sum"], 2), f"{dkey}|{a}"] for a, x in agg.items()]


def _receipt_date(doc_date):
    try:
        d = datetime.strptime(str(doc_date)[:10], "%Y-%m-%d") + timedelta(days=LEAD_DAYS)
        return d.strftime("%d.%m.%Y")
    except ValueError:
        return ""


def _receipt_row(r, line):
    """Повний рядок A:J «Надходження» (формули C, D, G — як у шаблоні)."""
    return [line["date"], line["code"],
            f'=IF(B{r}="";"";IFERROR(VLOOKUP(B{r};\'Закуп ТОП-50\'!$C$2:$E$51;2;FALSE);"код не з ТОП-50"))',
            f'=IF(B{r}="";"";IFERROR(VLOOKUP(B{r};\'Закуп ТОП-50\'!$C$2:$E$51;3;FALSE);""))',
            line["qty"], line["vol"],
            f'=IF(OR(B{r}="";E{r}="");"";IF(D{r}="мл";IF(F{r}="";"вкажіть обʼєм";E{r}*F{r});E{r}))',
            line["supplier"], line["comment"], line["key"]]


def plan_receipts(journal, mapping, existing_keys, units):
    """Журнал + відповідності → нові рядки «Надходження». units: {код: 'мл'|'шт'}."""
    out = []
    for j in journal:
        j = list(j) + [""] * (10 - len(j))
        group, kind, number, ddate, art, name, qty, key = j[1], j[2], j[3], j[4], j[5], j[6], j[7], j[9]
        if not key or key in existing_keys:
            continue
        m = mapping.get((str(group), str(art)))
        if not m or m["status"] != "так" or not m["code"]:
            continue
        qty = invoice_parse.num(qty) or 0
        if not qty:
            continue
        unit = units.get(m["code"])
        if unit == "мл":
            q, vol = qty, m["mult"]
        else:
            q, vol = qty * (m["mult"] or 1), ""
        dd = str(ddate)[:10]
        out.append({"date": _receipt_date(dd), "code": m["code"], "qty": q, "vol": vol, "supplier": group, "key": key,
                    "comment": f"авто: {kind or 'док.'}{f' № {number}' if number else ''} від {dd[8:10]}.{dd[5:7]} · {art}"})
    return out




def sync(svc=None, dry=False):
    """Журнал → «Надходження» (лише нові ключі). Повертає кількість дописаних рядків."""
    svc = svc or _svc()
    ensure_tabs(svc)
    journal = _get(svc, f"'{JOURNAL}'!A2:J20000", "UNFORMATTED_VALUE")
    mapping = read_map(svc)
    rec = _get(svc, f"'{RECEIPTS}'!A2:J3000")
    keys = {str((list(r) + [""] * 10)[9]).strip() for r in rec} - {""}
    top = _get(svc, "'Закуп ТОП-50'!C2:E51")
    units = {r[0]: (r[2] if len(r) > 2 else "") for r in top if r}
    lines = plan_receipts(journal, mapping, keys, units)
    if dry or not lines:
        return lines
    # вільні рядки: A і B порожні (формули C/D/G у шаблоні не заважають)
    free, data = [], []
    r = 2
    occupied = [(list(x) + ["", ""])[:2] for x in rec]
    for line in lines:
        while r - 2 < len(occupied) and (str(occupied[r - 2][0]).strip() or str(occupied[r - 2][1]).strip()):
            r += 1
        data.append({"range": f"'{RECEIPTS}'!A{r}:J{r}", "values": [_receipt_row(r, line)]})
        free.append(r)
        r += 1
    svc.values().batchUpdate(spreadsheetId=SPREADSHEET_ID,
                             body={"valueInputOption": "USER_ENTERED", "data": data}).execute()
    log.info("receipts: +%d rows into «%s» (rows %s)", len(lines), RECEIPTS, free)
    return lines


def ingest(data: bytes, filename: str, msg_dt: str, url: str = None, svc=None):
    """Один файл/посилання → журнал (+ нові артикули у відповідності) → sync. Повертає короткий підсумок."""
    doc = invoice_parse.parse(data, filename)
    if not doc or not doc.get("items"):
        return {"status": "skip", "file": filename}
    group = supplier_group(doc, store_of(url))
    if group in MANUAL_GROUPS or group == "тара":
        return {"status": "manual", "group": group, "file": filename}
    svc = svc or _svc()
    ensure_tabs(svc)
    dkey = doc_key(group, doc, filename)
    journal = _get(svc, f"'{JOURNAL}'!J2:J20000")
    seen_docs = {"|".join(str(r[0]).split("|")[:2]) for r in journal if r}
    if dkey in seen_docs:
        return {"status": "dup", "group": group, "number": doc.get("number")}
    rows = journal_rows(group, doc, msg_dt, dkey)
    svc.values().append(spreadsheetId=SPREADSHEET_ID, range=f"'{JOURNAL}'!A1", valueInputOption="RAW",
                        insertDataOption="INSERT_ROWS", body={"values": rows}).execute()
    mapping = read_map(svc)
    new = [[group, r[5], r[6], "", "", "новий", f"вперше {r[4]}"] for r in rows if (group, str(r[5])) not in mapping]
    if new:
        svc.values().append(spreadsheetId=SPREADSHEET_ID, range=f"'{MAPTAB}'!A1", valueInputOption="RAW",
                            insertDataOption="INSERT_ROWS", body={"values": new}).execute()
    added = sync(svc)
    return {"status": "ok", "group": group, "number": doc.get("number"), "lines": len(rows), "new_arts": len(new),
            "receipts": len(added)}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if len(sys.argv) > 1 and sys.argv[1] == "sync":
        res = sync(dry="--dry" in sys.argv)
        for x in res:
            print(x)
        print(len(res), "rows")
