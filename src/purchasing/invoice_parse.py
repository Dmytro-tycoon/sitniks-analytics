"""Розбір рахунків / накладних постачальників (PDF KeyCRM, PDF/XLS 1С/BAS) → шапка + позиції.

Перенесено з ~/Documents/ШІ/закупівлі/extract_docs.py + extract_invoices.py (перевірено на 676 документах 04–12.2026).
Повертає: {kind, number, date (YYYY-MM-DD), supplier, total, items: [{sku, name, qty, sum}]}
"""
import io
import re

MONTHS = {"січня": 1, "лютого": 2, "березня": 3, "квітня": 4, "травня": 5, "червня": 6, "липня": 7,
          "серпня": 8, "вересня": 9, "жовтня": 10, "листопада": 11, "грудня": 12,
          "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7,
          "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}
PAY_NAME = re.compile(r"DocumentsReportEPS|payment_receipt|receipt_doc|kvytan|privat24|повернення|заява", re.I)
PAY_TEXT = re.compile(r"ПЛАТ[IІ]ЖНА ІНСТРУКЦ|Квитанц|Платіжна інструкція", re.I)
MONEY = re.compile(r"-?[\d\s\xa0]*\d[,.]\d{2}\s*₴|-?\d+\s*₴|(?<![\d.,])\d{1,3}(?:[ \xa0]\d{3})*\.\d{2}(?![\d])")


def num(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).replace("\xa0", "").replace(" ", "").replace("₴", "").replace("грн", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_date(text):
    m = re.search(r"від\s+(\d{1,2})\s+([а-яіїє]+)\s+(\d{4})", text, re.I) or \
        re.search(r"от\s+(\d{1,2})\s+([а-я]+)\s+(\d{4})", text, re.I)
    if m and m.group(2).lower() in MONTHS:
        return f"{m.group(3)}-{MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    m = re.search(r"від\s+(\d\d)[._](\d\d)[._](\d{4})", text)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return None


def header(text):
    h = {}
    m = re.search(r"(Видаткова накладна|Рахунок[- ]на оплату(?: покупцю)?|Рахунок-фактура|Рахунок|Замовлення покупця"
                  r"|Заказ покупателя|Счет на оплату)\s*№\s*([\w\-/]+)", text, re.I)
    if m:
        h["kind"], h["number"] = m.group(1), m.group(2)
    h["date"] = parse_date(text)
    m = re.search(r"(?m)^Постачальник:?\s*\|?\s*\n?\s*(.+)", text)
    if m:
        h["supplier"] = m.group(1).strip(" |")
    m = re.search(r"на суму\s+([\d\s\xa0]+[,.]\d\d)", text)
    if m:
        h["total"] = num(m.group(1))
    return h


# ---------- xls / xlsx ----------
def rows_xls(data: bytes, filename: str):
    if filename.lower().endswith(".xlsx"):
        import openpyxl
        ws = openpyxl.load_workbook(io.BytesIO(data), data_only=True).worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    import xlrd
    s = xlrd.open_workbook(file_contents=data).sheet_by_index(0)
    return [s.row_values(r) for r in range(s.nrows)]


def items_from_rows(rows):
    items, col = [], None
    for r in rows:
        cells = [("" if c is None else str(c)).strip() for c in r]
        low = [c.lower() for c in cells]
        if col is None:
            name_i = next((i for i, c in enumerate(low) if c.startswith(("товар", "найменування", "назва"))), None)
            qty_i = next((i for i, c in enumerate(low) if c.startswith(("кіл", "кол"))), None)
            if name_i is not None and qty_i is not None:
                sums = [i for i, c in enumerate(low) if c.startswith("сума")]
                price_i = next((i for i, c in enumerate(low) if c.startswith("ціна") or c.startswith("цена")), None)
                sku_i = next((i for i, c in enumerate(low) if c.startswith(("артикул", "код"))), None)
                col = dict(name=name_i, qty=qty_i, price=price_i, sum=sums[-1] if sums else None, sku=sku_i)
            continue
        if any(c.startswith(("разом", "всього", "усього", "итого")) for c in low if c):
            if items:
                break
            continue
        first = next((c for c in cells if c), "")
        if not re.match(r"^\d+(\.0)?$", first):
            continue

        def at(i, numeric=False):
            if i is None:
                return None
            for j in (i, i + 1, i - 1, i + 2):  # значення може бути в сусідній (об'єднаній) клітинці
                if 0 <= j < len(cells) and cells[j]:
                    if numeric and num(cells[j]) is None:
                        continue
                    return num(cells[j]) if numeric else cells[j]
            return None
        name, qty = at(col["name"]), at(col["qty"], True)
        total = num(cells[col["sum"]]) if col["sum"] is not None and col["sum"] < len(cells) and cells[col["sum"]] else 0.0
        sku = at(col["sku"]) if col["sku"] is not None else ""
        if not name or qty is None:
            continue
        items.append({"sku": re.sub(r"\.0$", "", str(sku or "")), "name": name, "qty": qty, "sum": total or 0.0})
    return items


# ---------- pdf ----------
def items_keycrm(text):
    """KeyCRM (Usolab / as-cosm / Aboutskin): № / Артикул / Назва / Кількість / Ціна / Сума / Знижка."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    try:
        n0 = next(k for k, l in enumerate(lines) if l.startswith("Назва товару") or l.startswith("Найменування"))
        i = next(k for k in range(n0, len(lines)) if lines[k] == "1")
    except StopIteration:
        return []
    hdr = " ".join(lines[n0:i])
    disc_first = "Знижка" in hdr and hdr.rfind("Знижка") < hdr.rfind("Сума")
    blocks, cur = [], None
    for l in lines[i:]:
        if re.match(r"^(Разом|Всього|Усього|Сума за товари|Сума:)", l):
            break
        if re.fullmatch(r"\d{1,3}", l) and (cur is None or MONEY.search(" ".join(cur))):
            cur = []
            blocks.append(cur)
            continue
        if cur is not None:
            cur.append(l)
    items = []
    for b in blocks:
        joined = " ".join(b)
        money = [num(x) for x in MONEY.findall(joined)]
        mq = re.search(r"(\d+(?:[.,]\d+)?)\s*шт", joined)
        if not mq and "шт" in b:
            k = b.index("шт")
            if k + 1 < len(b) and re.fullmatch(r"\d+(?:[.,]\d+)?", b[k + 1]):
                mq = re.match(r"(.+)", b[k + 1])
        if not money or not mq:
            continue
        qty = num(mq.group(1))
        price = money[0]
        if disc_first:
            total = money[-1] if len(money) > 2 else price * qty
        else:
            total = money[1] if len(money) > 1 else price * qty
            total = total - abs((money[2] if len(money) > 2 else 0) or 0)
        text_lines = [l for l in b if not MONEY.search(l) and not re.fullmatch(r"\d+(?:[.,]\d+)?\s*(шт\.?)?|шт\.?|[\d.,]+\s*₴", l)]
        sku = text_lines.pop(0) if text_lines and re.fullmatch(r"[A-Za-z0-9\-_.]{2,20}", text_lines[0]) else ""
        name = re.sub(r"\s+", " ", " ".join(text_lines)).strip()
        name = re.sub(r"\s*\d+(?:[.,]\d+)?\s*шт\.?.*$", "", name)
        items.append({"sku": sku, "name": name, "qty": qty, "sum": round(total, 2)})
    return items


def _is_money(l):
    return re.match(r"^[\d\s\xa0]+[,.]\d{2}\s*(₴|грн)?$", l) is not None


def _block_item(block):
    m0 = re.match(r"^\d{1,3}\s+(.+)$", block[0])
    body = ([m0.group(1)] if m0 else []) + block[1:]
    money = [l for l in body if _is_money(l)]
    if not money:
        return None
    total = num(money[-1])
    qty = None
    for l in body:
        m = re.match(r"^(\d{1,4}(?:[.,]\d+)?)\s*(шт\.?|уп\.?|фл\.?|од\.?)?$", l)
        if m and not _is_money(l):
            qty = num(m.group(1))
            break
    text = [l for l in body if not _is_money(l) and not re.match(r"^\d{1,4}(?:[.,]\d+)?\s*(шт\.?|уп\.?|фл\.?|од\.?|мл|г)?$", l)]
    sku = ""
    if text and re.match(r"^[A-Za-z0-9\-]{3,}$", text[0]):
        sku = text.pop(0)
    name = " ".join(text)
    m = re.match(r"^(\d{3,7})\s+(.+)", name)
    if not sku and m:
        sku, name = m.group(1), m.group(2)
    if qty is None and len(money) >= 2 and num(money[0]):
        qty = round(total / num(money[0]), 3)
    return {"sku": sku, "name": name.strip(), "qty": qty, "sum": total}


def items_from_pdf_text(t):
    """1С/BAS-накладні (Renew тощо): блоки між номером рядка і сумою."""
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    try:
        start = next(i for i, l in enumerate(lines) if re.match(r"^(Сума|Ціна|Ціна, грн)$", l, re.I))
    except StopIteration:
        return []
    i = start + 1
    while i < len(lines) and re.match(r"^(Сума|Ціна|без знижки|Знижка|з ПДВ|без ПДВ|Од\.?|Кіл.*|грн\.?)$", lines[i], re.I):
        i += 1
    items, block = [], []
    for l in lines[i:]:
        if re.match(r"^(Разом|Всього|Усього|Итого)", l, re.I):
            break
        if re.match(r"^\d{1,3}(\s+\S.*)?$", l) and not _is_money(l) and \
                (not block or (len(block) >= 3 and _is_money(block[-1]))):
            if block and (it := _block_item(block)):
                items.append(it)
            block = [l]
        else:
            block.append(l)
    if block and (it := _block_item(block)):
        items.append(it)
    return [x for x in items if x.get("qty")]


def scale_to_total(items, total):
    """Знижка на весь документ: сума позицій > «на суму» → пропорційно зменшуємо."""
    s = sum(i["sum"] or 0 for i in items)
    if items and total and s and abs(s - total) > 1 and 0.5 < total / s < 1.25:
        k = total / s
        for i in items:
            i["sum"] = round((i["sum"] or 0) * k, 2)
    return items


def parse(data: bytes, filename: str):
    """→ dict або None (платіжка / не документ / не розібрано)."""
    name = filename or ""
    low = name.lower()
    if PAY_NAME.search(name):
        return None
    if low.endswith((".xls", ".xlsx")):
        rows = rows_xls(data, name)
        text = "\n".join(" | ".join(str(c).strip() for c in r if c not in (None, "")) for r in rows)
        h = header(text)
        h["items"] = scale_to_total(items_from_rows(rows), h.get("total"))
        h["text"] = text[:3000]
        return h
    if data[:4] == b"%PDF":
        import fitz
        text = "\n".join(pg.get_text() for pg in fitz.open(stream=data, filetype="pdf"))
        if PAY_TEXT.search(text):
            return None
        h = header(text)
        m = re.search(r"Постачальник:\s*(.+)", text)
        if m:
            h["supplier"] = m.group(1).strip()
        items = items_keycrm(text) or items_from_pdf_text(text)
        h["items"] = scale_to_total(items, h.get("total"))
        h["text"] = text[:3000]
        return h
    return None
