"""Коротка назва засобу для повідомлень клієнткам («як вам крем Bio Renaturation Repair?»).

Власник 07.12.2026: якщо засобів кілька (або клієнтка вже має від нас інші креми) — називати
конкретний засіб, а не «як вам крем?».

Порядок: ручна назва з config/product_short_names.json (ключ — назва товару в Sitniks) →
автоматично: тип засобу + латинська назва лінійки (Usolab, AG Skin…) або ключові українські
слова + бренд (Smart4Derma, CHRISTINA…).
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Optional

CONFIG = os.path.join(os.path.dirname(__file__), "..", "..", "config", "product_short_names.json")

# як показувати бренд у тексті
BRAND_SHOW = {"S4Derma": "Smart4Derma", "S4D": "Smart4Derma", "Logically, Skin": "Logically", "USOLAB": "Usolab",
              "CHRISTINA": "Christina", "Holly Land": "Holy Land", "Dr. Ceuracle": "Dr.Ceuracle", "Palab": "PALAB",
              "Allies of Skin": "Allies of Skin"}
BRANDS = ["Dr. Spiller", "Smart4Derma", "S4Derma", "S4D", "CHRISTINA", "Christina", "Usolab", "USOLAB", "Dr. Ceuracle",
          "Dr.Ceuracle", "Medicube", "Medik8", "CUSKIN", "Needly", "Arocell", "Benton", "Renew", "Phyto-C", "Instytutum",
          "Allies of Skin", "Holly Land", "Holy Land", "VT Cosmetics", "VT", "Rejuran", "REJURAN", "Aboutskin", "Melume",
          "AG Skin", "Logically, Skin", "Logically", "RejudiCare", "Derma Factory", "Hubislab", "MAIS", "Nuselique",
          "Hadat", "Braderm", "CHI", "Rated Green", "Palab", "PALAB", "Lipss", "Dermafirm", "Dermislab",
          "Mediceuticals", "Triology", "Pelart", "Acwell", "Koy", "AQUALIA", "EZEN"]

GENERIC_EN = {
    "cream", "creme", "eye", "eyes", "toner", "serum", "ampoule", "ampule", "mist", "cleanser", "cleansing", "gel",
    "foam", "foaming", "lotion", "mask", "essence", "pads", "pad", "balm", "oil", "fluid", "emulsion", "spf", "pa",
    "moisturising", "moisturizing", "moisturiser", "moisturizer", "face", "facial", "for", "and", "with", "the", "of",
    "skin", "care", "night", "day", "sunscreen", "sun", "cushion", "patch", "patches", "spray", "peel", "peeling",
    "scrub", "powder", "enzyme", "milk", "water", "tonic", "set", "kit", "mini", "booster", "concentrate",
    "tone", "cleanse", "wash", "lip", "lips", "body", "hand", "hair", "shampoo", "conditioner", "solution", "ml",
}
HEAD = re.compile(r"(крем|тонер|тонік|гел[ья]|сироватк|маск|пінк|есенц|флю[їи]д|емульс|лосьйон|олі[яї]|бальзам|пудр|"
                  r"міст|молочко|кушон|патч|спрей|ампул|концентрат|пілінг|скраб|гоммаж|мило|бустер|еліксир|набір|"
                  r"засіб|праймер|база|сонцезах|санблок|філер|шампунь|кондиціонер|вода|диски|пади|блиск|карбоксітерапі|присушк|педи)", re.I)
ADJ = re.compile(r"(ий|ій|ова|ове|ові|ний|на|не|ні|ного|ної|ому|ним|ною|ку|ю)$")  # «кремова», «сонцезахисний», «тоніку»
PREP = {"для", "з", "із", "зі", "під", "на", "проти", "від"}


@lru_cache(maxsize=1)
def _config() -> dict:
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _overrides() -> dict:
    return _config().get("names", {})


def name_by_sku(sku: Optional[str]) -> Optional[str]:
    return _config().get("skus", {}).get((sku or "").strip().upper()) if sku else None


def clean(title: str) -> str:
    t = title or ""
    t = re.sub(r"^\s*(О-П|S4D)\s+", "", t, flags=re.I)
    t = re.sub(r"\(sku[^)]*\)", "", t, flags=re.I)
    t = re.sub(r"Об'?’?єм\s*-.*$", "", t, flags=re.I)
    t = re.sub(r"Бренд\s*-.*$", "", t, flags=re.I)
    t = re.sub(r"\(\s*\d.*?\)", "", t)
    t = re.sub(r",?\s*\d+[.,]?\d*\s*(мл|ml|г|g|шт|pcs|од)\b\.?", "", t, flags=re.I)
    t = re.sub(r",\s*\d+\s*(?=\(|$)", "", t)
    return re.sub(r"\s+", " ", t).strip(" ,.-–")


def brand_of(title: str, brand: Optional[str] = None) -> Optional[str]:
    if brand:
        return BRAND_SHOW.get(brand, brand)
    for b in sorted(BRANDS, key=len, reverse=True):
        if re.search(r"(?<![A-Za-z])" + re.escape(b) + r"(?![A-Za-z])", title or "", re.I):
            return BRAND_SHOW.get(b, b)
    return None


def _strip_brands(s: str) -> str:
    for b in sorted(BRANDS, key=len, reverse=True):
        s = re.sub(r"(?<![A-Za-z])" + re.escape(b) + r"(?![A-Za-z])", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" ,.-&")


def _generic(w: str) -> bool:
    w = w.lower().strip(".+,")
    return w in GENERIC_EN or bool(re.fullmatch(r"spf\d*\+*|pa\+*|\d+[%+]*|\d+x|\d+ea|1ea|k|c|b5", w))


def latin_name(t: str) -> Optional[str]:
    """Назва лінійки латиницею без бренду й загальних слів: «Bio Renaturation Repair»."""
    runs = re.findall(r"[A-Za-z][A-Za-z0-9.&'’+\-]*(?:\s+[A-Za-z0-9][A-Za-z0-9.&'’+%\-]*)*", t)
    best = None
    for r in runs:
        words = _strip_brands(r).split()
        if not words or all(_generic(w) for w in words):
            continue
        while words and _generic(words[0]):
            words.pop(0)
        words = words[:4]
        while words and (_generic(words[-1]) or words[-1].lower() in {"and", "with", "&"}):
            if len(words) >= 2 and words[-2].lower() in {"vitamin", "vita"} and len(words[-1]) == 1:
                break
            words.pop()
        s = " ".join(words)
        if len(s) < 4:
            continue
        if best is None or len(s) > len(best):
            best = s
    if best and best.upper() == best and len(best) > 4:
        best = " ".join(w if len(w) <= 3 and w not in ("BIO",) else w.capitalize() for w in best.split())
    return best


def head_word(t: str) -> Optional[str]:
    base = re.sub(r"[A-Za-z][A-Za-z0-9.&'’+\-\s]*", " ", t)
    for w in re.split(r"[\s,()«»“”]+", base):
        if w and HEAD.match(w) and not ADJ.search(w.lower()):
            return w.lower()
    return None


def ukr_name(t: str) -> Optional[str]:
    """Ключові українські слова навколо типу засобу: «нічний ліфтинг-крем», «крем під очі з пептидами»."""
    q = re.search(r"«([^»]{3,40})»", t)
    base = re.sub(r"«[^»]*»", " ", t)
    base = re.sub(r"\([^)]*\)", " ", base)
    base = re.sub(r"[A-Za-z][A-Za-z0-9.&'’+\-\s]*", " ", base)
    toks = [w for w in re.split(r"[\s,]+", base) if w]
    h = next((i for i, w in enumerate(toks) if HEAD.search(w)), None)
    if h is None:
        return None
    out = ([toks[h - 1]] if h > 0 and toks[h - 1].lower() not in PREP | {"та", "і", "й"} else []) + [toks[h]]
    j = h + 1
    if h == 0 and j < len(toks) and re.search(r"(ий|ій|а|е|і)$", toks[j].lower()) and toks[j].lower() not in PREP:
        out.append(toks[j])
        j += 1
    if j < len(toks) and toks[j].lower() in PREP:
        tail = toks[j:j + 4]
        # обрізаємо хвіст на «та/і»
        for k, w in enumerate(tail):
            if w.lower() in {"та", "і", "й"}:
                tail = tail[:k]
                break
        if tail and re.search(r"(ої|ого|их|ій)$", tail[-1].lower()):
            tail = []   # «для чутливої (та куперозної шкіри)» — обрізане, без нього краще
        out += tail
    s = " ".join(w if len(w) == 1 else w.lower() for w in out)
    if q:
        s += " «" + q.group(1).capitalize() + "»"
    return s


def short_name(title: str, brand: Optional[str] = None, noun: Optional[str] = None) -> str:
    """noun — тип засобу з kind_of() («крем для очей», «сироватка»)."""
    ov = _overrides().get((title or "").strip())
    if ov:
        return ov
    t = clean(title)
    b = brand_of(title, brand)
    ln = latin_name(t)
    if ln:
        head = head_word(t) or noun or "засіб"
        if noun == "крем для очей" and head.startswith("крем"):
            head = "крем для очей"
        return f"{head} {ln}"
    un = ukr_name(t) or noun or "засіб"
    if b and "«" not in un and b.lower() not in un.lower():
        un = f"{un} {b}"
    return un


def gender_of(name: str) -> str:
    """Рід головного слова назви: m / f / n / p (для «комфортний/-а/-е/-і»)."""
    for w in name.split():
        if HEAD.match(w) and not ADJ.search(w.lower()):
            w = w.split("-")[0].lower()
            if w in ("засіб", "набір", "крем", "тонер", "тонік", "гель", "бальзам", "флюїд", "міст", "кушон", "спрей",
                     "пілінг", "скраб", "гоммаж", "бустер", "еліксир", "праймер", "санблок", "філер", "шампунь",
                     "кондиціонер", "концентрат", "лосьйон", "блиск"):
                return "m"
            if w.endswith(("и", "і")):
                return "p"
            if w.endswith(("а", "я")):
                return "f"
            if w.endswith(("о", "е")):
                return "n"
            return "m"
    return "m"
