"""Інвентаризація через бот закупівель: логіка кроків і запис у «Закуп товару» (16.12.2026).

Кожна відповідь одразу пишеться у «Закуп ТОП-50» (K — залишок, L — дата) і в журнал «Інвентаризація (бот)».
Журнал — і історія, і пам'ять: після перезапуску бота сесія продовжується з місця, де зупинились.
"""
import re
from datetime import date, datetime, timedelta

from src.purchasing.stock_auto import (FIRST, KYIV, LAST, SHARED_JARS, SPREADSHEET_ID, TOP, read_sheet,
                                       split_receipts)

LOG = "Інвентаризація (бот)"
LOG_HDR = ["Час", "Сесія", "Подія", "Код", "Товар", "Цілих банок", "Відкрита, мл", "Разом", "Од.",
           "Дата залишку", "Було за розрахунком", "Різниця", "Хто", "ID", "Попередні K / L"]
# порядок обходу: бренди, усередині — розпив і пакування одного засобу поруч
ORDER = ("U-12 U-12-30 U-5 U-5-50 U-5-100 U-23 U-23-15 U-65-50 U-6 U-29 U-29-70 U-17 U-3 U-13 U-13-50 U-9 U-21 "
         "U-20 U-20-150 U-15 U-15-150 U-14 U-14-150 U-26 S-26-150 U-31 U-31-50 U-27 U-39-20 U-40-15 "
         "AG-1 AG-1-50OP S4-27 S-11-50 S4-41 S4-38 S4-55 S4-34 S4-16 S4-90 S-34-30 S-15 S-1-250 S-23-250 "
         "S4-20 S-17-250 S-2-250 HUB-1 HUB-2 R-1 AR-5-15").split()
FRACTIONS = [("¼", .25), ("½", .5), ("¾", .75), ("майже повна", .9)]
# клієнтське пакування того ж засобу під іншим кодом: рахується окремою позицією → підказка «не порахуйте двічі»
PACK_VOLS = {"S4-27": 50, "S4-90": 30, "U-26": 150, "U-20": 120}
PACK_OF = {pack: (dec, vol) for dec, (pack, vol) in SHARED_JARS.items()}


def num(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace("\xa0", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def parse_number(text):
    """«3», «3 шт», «120 мл», «2,5» → число; усе інше (мінус, кілька чисел, слова) → None."""
    m = re.fullmatch(r"\s*(\d{1,5}(?:[.,]\d+)?)\s*(?:шт|мл|г|ml)?\.?\s*", text or "", re.I)
    return float(m.group(1).replace(",", ".")) if m else None


def load_items(svc):
    vals = svc.values().get(spreadsheetId=SPREADSHEET_ID, range=f"'{TOP}'!A{FIRST}:Z{LAST}",
                            valueRenderOption="UNFORMATTED_VALUE").execute().get("values", [])
    items = []
    packs = {str(r[2]).strip() for r in vals if len(r) > 2 and r[1] == "пакування"}
    for i, r in enumerate(vals, FIRST):
        r = r + [""] * (26 - len(r))
        code = str(r[2]).strip()
        if not code:
            continue
        decant = r[1] == "розпив"
        vols = [int(x) for x in re.findall(r"(\d+)\s*мл", str(r[22]))] if decant else []
        vol = int(num(r[18]) or num(r[25]) or 0) if decant else 0
        if vol and vol not in vols:
            vols.insert(0, vol)
        own_row = [x for x in vols if f"{code}-{x}" in packs or x == PACK_VOLS.get(code)]  # є окремим рядком
        vols.sort(reverse=True)
        only_shared = decant and code in SHARED_JARS and vols == [SHARED_JARS[code][1]]
        items.append({"row": i, "code": code, "name": str(r[3]).strip(), "decant": decant, "unit": str(r[4]).strip(),
                      "max": num(r[7]) or 0, "vol": vol, "vols": vols, "only_shared": only_shared, "own_row": own_row,
                      "prev": [r[10], r[11]], "calc": num(r[15]) if r[15] != "" else None})
    pos = {c: n for n, c in enumerate(ORDER)}
    items.sort(key=lambda x: (pos.get(x["code"], 999), x["row"]))
    return items


class Walk:
    """Стан обходу однієї людини. step: whole → open (розпив) | confirm | vol."""

    def __init__(self, items, session, day, test=False, done=()):
        self.items, self.session, self.day, self.test = items, session, day, test
        extra = {"S4-27": "S-11-50", "S4-90": "S-34-30", "U-26": "S-26-150", "U-20": "U-20-150"}
        self.own_packs = {extra.get(x["code"]) or f"{x['code']}-{v}" for x in items if x["decant"] for v in x["own_row"]}
        self.done = dict(done)  # код → запис | None (пропущено)
        self.i = next((n for n, x in enumerate(items) if x["code"] not in self.done), len(items))
        self._reset()

    def _reset(self):
        self.lots, self.pending, self.page = [], None, 0  # page — «Більша кількість»
        it = self.item
        self.vol = it["vol"] if it else 0
        self.step = "open" if it and it["only_shared"] else "whole"

    @property
    def item(self):
        return self.items[self.i] if self.i < len(self.items) else None

    @property
    def key(self):
        """Мітка кроку для кнопок: натискання на стару картку ігнорується."""
        return f"{self.i}.{self.step}.{len(self.lots)}.{self.vol}"

    def back(self):
        if self.step in ("confirm", "vol") or self.lots or self.vol != self.item["vol"]:
            self._reset()
        elif self.i:
            self.i -= 1
            self.done.pop(self.item["code"], None)
            self._reset()

    def skip(self):
        self.done[self.item["code"]] = None
        self._next()

    def _next(self):
        self.i += 1
        while self.item and self.item["code"] in self.done:  # після «Продовжити» — лише незроблені
            self.i += 1
        self._reset()

    def choose_vol(self, v):
        self.vol, self.step, self.page = int(v), "whole", 0

    def answer(self, n):
        """Число для поточного кроку → готовий запис, "ask" (наступний крок) або "bad"."""
        it = self.item
        if self.step == "vol":
            if not 5 <= n <= 5000:
                return "bad"
            self.choose_vol(n)
            return "ask"
        if self.step == "whole":
            if n != int(n):
                return "bad"
            if not it["decant"]:
                return self._finish([], 0, int(n))
            self.lots = [x for x in self.lots if x[1] != self.vol] + [(int(n), self.vol)]
            self.step = "open"
            return "ask"
        if self.step == "open":
            return self._finish(self.lots, n, sum(a * b for a, b in self.lots) + n)
        return "bad"

    def _finish(self, lots, opened, total):
        it = self.item
        rec = {"item": it, "lots": list(lots), "open": opened, "total": round(total)}
        biggest = max([it["vol"]] + it["vols"] + [b for _, b in lots]) if it["decant"] else 0
        if total > max(3 * it["max"], 4 * biggest, 10) or (it["decant"] and opened > 2 * max(biggest, 1)):
            self.pending, self.step = rec, "confirm"
            return "ask"
        return self.accept(rec)

    def accept(self, rec=None):
        rec = rec or self.pending
        self.done[rec["item"]["code"]] = rec
        self._next()
        return rec


def lots_text(rec):
    it = rec["item"]
    if not it["decant"]:
        return f"{rec['total']} шт"
    parts = [f"{a} × {b} мл" for a, b in rec["lots"] if a]
    if rec["open"]:
        parts.append(f"відкрита {rec['open']:g} мл")
    return f"{rec['total']} мл" + (f" ({' + '.join(parts)})" if len(parts) > 1 or (parts and rec["lots"]) else "")


# ---------- таблиця ----------

def ensure_log(svc):
    meta = svc.get(spreadsheetId=SPREADSHEET_ID, fields="sheets.properties.title").execute()
    if LOG not in {s["properties"]["title"] for s in meta["sheets"]}:
        svc.batchUpdate(spreadsheetId=SPREADSHEET_ID, body={"requests": [
            {"addSheet": {"properties": {"title": LOG, "gridProperties": {"frozenRowCount": 1}}}}]}).execute()
        svc.values().update(spreadsheetId=SPREADSHEET_ID, range=f"'{LOG}'!A1", valueInputOption="RAW",
                            body={"values": [LOG_HDR]}).execute()


def log_row(svc, session, event, who, uid, **k):
    row = [datetime.now(KYIV).strftime("%Y-%m-%d %H:%M:%S"), session, event, k.get("code", ""), k.get("name", ""),
           k.get("whole", ""), k.get("open", ""), k.get("total", ""), k.get("unit", ""), k.get("day", ""),
           k.get("calc", ""), k.get("diff", ""), who, str(uid), k.get("prev", "")]
    svc.values().append(spreadsheetId=SPREADSHEET_ID, range=f"'{LOG}'!A1:O1", valueInputOption="RAW",
                        insertDataOption="INSERT_ROWS", body={"values": [row]}).execute()


def read_log(svc):
    vals = svc.values().get(spreadsheetId=SPREADSHEET_ID, range=f"'{LOG}'!A2:O20000",
                            valueRenderOption="UNFORMATTED_VALUE").execute().get("values", [])
    return [r + [""] * (15 - len(r)) for r in vals]


def allowed_ids(log):
    ok = {}
    for r in log:
        if r[2] in ("доступ", "без доступу"):
            ok[str(r[13])] = r[2] == "доступ"
    return {int(u) for u, v in ok.items() if v}


def unfinished(log, uid, now=None, days=3):
    """Незавершена сесія людини не старша за days → (сесія, {код: True | None}); тренування не відновлюємо."""
    now = now or datetime.now(KYIV)
    ses, done = None, {}
    for r in log:
        if str(r[13]) != str(uid):
            continue
        if r[2] == "старт":
            ses, done = str(r[1]), {}
        elif str(r[1]) == ses and r[2] == "кінець":
            ses, done = None, {}
        elif str(r[1]) == ses and r[2] in ("пораховано", "пропущено"):
            done[str(r[3])] = {"item": {"code": str(r[3])}} if r[2] == "пораховано" else None
    if ses and (now.date() - date.fromisoformat(ses[:10])).days <= days:
        return ses, done
    return None


def save(svc, rec, session, day, who, uid):
    """Запис позиції: K, L; старі авто-цифри рядка очищаються до нічного перерахунку (вони від минулої дати)."""
    it, r = rec["item"], rec["item"]["row"]
    cur = svc.values().get(spreadsheetId=SPREADSHEET_ID, range=f"'{TOP}'!C{r}").execute().get("values", [[""]])
    if str(cur[0][0]).strip() != it["code"]:  # таблицю пересортували під час обходу
        col = svc.values().get(spreadsheetId=SPREADSHEET_ID, range=f"'{TOP}'!C{FIRST}:C{LAST}").execute().get("values", [])
        r = next(n for n, x in enumerate(col, FIRST) if x and str(x[0]).strip() == it["code"])
    serial = (day - date(1899, 12, 30)).days
    svc.values().batchUpdate(spreadsheetId=SPREADSHEET_ID, body={"valueInputOption": "RAW", "data": [
        {"range": f"'{TOP}'!K{r}:O{r}", "values": [[rec["total"], serial, "", "", ""]]},
        {"range": f"'{TOP}'!Q{r}", "values": [[""]]},
        {"range": f"'{TOP}'!Y{r}", "values": [[""]]},
        {"range": f"'{TOP}'!AA{r}", "values": [[""]]},
    ]}).execute()
    calc = it["calc"]
    log_row(svc, session, "пораховано", who, uid, code=it["code"], name=it["name"],
            whole="; ".join(f"{a}×{b}" for a, b in rec["lots"]) if it["decant"] else rec["total"],
            open=rec["open"] if it["decant"] else "", total=rec["total"], unit=it["unit"], day=day.strftime("%d.%m.%Y"),
            calc=round(calc) if calc is not None else "", diff=round(rec["total"] - calc) if calc is not None else "",
            prev=" / ".join(str(x) for x in it["prev"]) if any(x != "" for x in it["prev"]) else "")


def finish(svc, codes, now=None):
    """Надходження й «в дорозі» для порахованих рядків → (що замовити, що в дорозі)."""
    now = now or datetime.now(KYIV)
    rows, receipts = read_sheet(svc)
    inv_dt = {r["code"]: r["inv_dt"] for r in rows if r["inv"] not in ("", None) and r["inv_dt"] and r["code"] in codes}
    sp = split_receipts(receipts, inv_dt, now)
    data = []
    for r in rows:
        if r["code"] in inv_dt:
            got, way = sp.get(r["code"], (0, 0))
            data += [{"range": f"'{TOP}'!M{r['row']}", "values": [[round(got)]]},
                     {"range": f"'{TOP}'!Y{r['row']}", "values": [[round(way)]]}]
    if data:
        svc.values().batchUpdate(spreadsheetId=SPREADSHEET_ID, body={"valueInputOption": "RAW", "data": data}).execute()
    vals = svc.values().get(spreadsheetId=SPREADSHEET_ID, range=f"'{TOP}'!A{FIRST}:Z{LAST}",
                            valueRenderOption="UNFORMATTED_VALUE").execute().get("values", [])
    order, way = [], []
    for r in vals:
        r = r + [""] * (26 - len(r))
        if r[2] not in inv_dt:
            continue
        if num(r[17]):
            q = f"{num(r[19]):g} × {num(r[18]) or num(r[25]):g} мл" if r[1] == "розпив" and num(r[19]) else f"{num(r[17]):g} {r[4]}"
            order.append((r[2], r[3], q))
        if num(r[24]):
            way.append((r[2], r[3], f"{num(r[24]):g} {r[4]}"))
    return order, way


def stock_day(shipped_today, now=None):
    d = (now or datetime.now(KYIV)).date()
    return d if shipped_today else d - timedelta(days=1)
