"""Акційні подарунки, які менеджерки пишуть лише в коментарі замовлення (власник 28.12.2026).

До 31.12.2026 клієнткам кладуть у подарунок кушон Bloomveil (U-40-15) і/або набір Vita Ion-C (U-39-20).
У рядках замовлення їх немає («🎁кушон», «🎁сироватка», «+ Vita» в коментарі), тому залишок не зменшувався.
Рахуємо лише замовлення, створені в період акції; відправити їх можуть і в січні.

  • Спершу дивимось текст менеджерки; якщо подарунка там немає — рядок сайту «подарунок: …;».
  • «сироватка» / «віт С» — це Vita Ion-C лише після 🎁 (інакше це може бути товар із замовлення).
  • «зібрано крім …» — це про збірку, не подарунок.
  • Якщо товар уже доданий у замовлення рядком — удруге не рахуємо.
"""
import re
from datetime import date

CUSHION, VITA = "U-40-15", "U-39-20"
START, END = date(2026, 12, 21), date(2026, 12, 31)  # за датою створення замовлення, включно

SITE = re.compile(r"Сайт skin-one\.com\.ua.*", re.S)
SITE_GIFT = re.compile(r"подарунок:\s*([^;\n]+)", re.I)
PACKED = re.compile(r"зібрано\s+крім[^🎁\n]*", re.I)
CUSHION_RE = re.compile(r"кушон|cushion|bloomveil", re.I)
CUSHION_END = re.compile(r"кушон[^\w\n]*🎁[^\w\n]*$", re.I)  # «+кушон🎁», коли в замовленні є ще й куплений кушон
VITA_RE = re.compile(r"\bvita\b|набір\s+віта\b", re.I)
VITA_GIFT_RE = re.compile(r"\bvita\b|\bвіта\b|\bсиров|\bвіт\.?\s*[сc]\b", re.I)  # «сироваика», «сироваька» — теж


def gifts(comment, titles=(), skus=()) -> set:
    """Коментар замовлення + назви й SKU його рядків → коди подарунків."""
    text = comment or ""
    m = SITE.search(text)
    site, own = (m.group(0), text[:m.start()]) if m else ("", text)
    names = " ".join(t or "" for t in titles)
    found = set()
    for line in PACKED.sub(" ", own).splitlines():
        gift = line.partition("🎁")[2]
        if CUSHION_RE.search(gift if CUSHION_RE.search(names) else line) or CUSHION_END.search(line):
            found.add(CUSHION)
        if VITA_GIFT_RE.search(gift) or (VITA_RE.search(line) and not VITA_RE.search(names)):
            found.add(VITA)
    if not found:
        m = SITE_GIFT.search(site)
        if m:
            found = {c for c, rx in ((CUSHION, CUSHION_RE), (VITA, VITA_RE)) if rx.search(m.group(1))}
    return found - set(skus)


def order_gifts(order, created) -> set:
    """created — дата створення за Києвом."""
    if not created or not START <= created <= END:
        return set()
    lines = order.get("products") or []
    var = [p.get("productVariation") or {} for p in lines]
    return gifts(order.get("managerComment"), [p.get("title") or v.get("title") for p, v in zip(lines, var)],
                 [v.get("sku") for v in var])
