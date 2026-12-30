import asyncio
from datetime import date, datetime
from types import SimpleNamespace as NS

from src.purchasing import stocktake_extra as ex
from src.purchasing.stock_auto import KYIV, ItemMap, serial_to_dt

DAY = date(2026, 12, 29)
END = datetime(2026, 12, 30, tzinfo=KYIV)
ROWS = [{"row": n, "type": t, "code": c, "skus": s} for n, (t, c, s) in enumerate([
    ("пакування", "U-29-70", []), ("пакування", "AG-1-50OP", []), ("пакування", "U-40-15", []),
    ("пакування", "U-12-30", []), ("розпив", "U-5", ["U-5-20"])], 2)]
CODES = {r["code"] for r in ROWS}


def _o(n, comment, lines, ttn="", status="В роботі"):
    return {"orderNumber": n, "status": {"title": status}, "managerComment": comment, "createdAt": "2026-12-25T10:00:00Z",
            "delivery": {"billOfLading": ttn},
            "products": [{"title": t, "quantity": q, "productVariation": {"sku": s}} for s, t, q in lines]}


def test_alias_sku():
    assert ItemMap(ROWS).resolve("U-12-31", "Крем для очей, 30 мл") == ("U-12-30", 1.0)


def test_missing_lines():
    t = ["Ламелярний крем USOLAB, 70 мл", "Зволожуючий крем SPF 50+ AG Skin", "Сироватка"]
    assert ex.missing_lines("❗️зібрано крім спф\nІваненко", t) == {1}
    assert ex.missing_lines("❗️зібрано крім під очі❗️оригінали", ["Крем для шкіри навколо очей", "Пінка"]) == {0}
    assert ex.missing_lines("✅зібрано❗️оригінали", t) == set()
    assert ex.missing_lines("❗️зібрано крім патчі", t) == set()      # немає в списку — людина побачить фразу


def test_pick_collected():
    lam, spf = ("U-29-70", "Ламелярний крем, 70 мл", 1), ("AG-1-50OP", "Крем SPF 50+", 1)
    orders = [_o(1, "❗️зібрано крім спф🎁кушон\nПІБ 0671234567", [lam, spf]),
              _o(2, "🎁кушон", [lam]),                                       # не зібране
              _o(3, "✅зібрано", [lam], status="Відмінено"),
              _o(4, "✅зібрано", [("U-5-20", "Крем, 20 мл", 2)], ttn="A"),    # ТТН після дати залишку — ще спишеться
              _o(5, "✅зібрано", [lam], ttn="B"),                             # ТТН до дати залишку — вже списано
              _o(6, "✅зібрано самовивіз", [lam], status="Виконано"),
              _o(7, "✅зібрано", [lam], status="Відправлено")]
    track = {"A": (datetime(2026, 12, 30, 9, tzinfo=KYIV), "1"), "B": (datetime(2026, 12, 29, 9, tzinfo=KYIV), "1")}
    got = ex.pick_collected(orders, ItemMap(ROWS), CODES, END, track)
    assert {(x["n"], x["code"], x["qty"], x["on"]) for x in got} == {
        ("1", "U-29-70", 1, True), ("1", "AG-1-50OP", 1, False), ("1", "U-40-15", 1, True), ("4", "U-5", 40, True)}
    assert ex.added(got) == {"U-29-70": 1, "U-40-15": 1, "U-5": 40}
    assert all("ПІБ" not in x["note"] and "067" not in x["note"] for x in got)


def _vals():
    s = ex._serial
    row = lambda d, c, q, doc: [s(d), c, c, "шт", q, "", q, "Usolab", f"авто: Рахунок № {doc} від 28.12 · X", f"Usolab|{doc}|{c}"]  # noqa: E731
    return [row(date(2026, 12, 30), "U-40-15", 5, "3740"), row(date(2026, 12, 30), "U-29-70", 3, "3740"),
            row(date(2026, 12, 28), "U-5", 100, "3701"), row(date(2026, 12, 20), "U-5", 100, "3600"),
            row(date(2026, 12, 31), "U-40-15", 1, "3770")]


def test_receipts_question_and_moves():
    d = ex.pick_receipts(_vals(), CODES, DAY)
    assert [(x["title"], x["on"], len(x["items"])) for x in d] == [
        ("№ 3701 від 28.12", True, 1), ("№ 3740 від 28.12", False, 2), ("№ 3770 від 28.12", False, 1)]
    assert ex.receipt_moves(d, DAY, date(2026, 12, 30)) == []            # відповіді збіглися з таблицею
    d[0]["on"], d[1]["on"] = False, True
    m = ex.receipt_moves(d, DAY, date(2026, 12, 30))
    assert [(x[0], x[4]) for x in m] == [(4, date(2026, 12, 31)), (2, DAY), (3, DAY)]
    assert serial_to_dt(ex._serial(DAY)) == END                          # дата = день залишку → вдруге не додається


class Sheet:
    """Мінімальна таблиця: get за діапазоном, записи складає."""

    def __init__(self, **ranges):
        self.r, self.w, self.a = ranges, [], []

    def values(self):
        return self

    def get(self, range, **_):
        v = next(v for k, v in self.r.items() if k in range)
        return NS(execute=lambda: {"values": v})

    def batchUpdate(self, body, **_):
        self.w += body["data"]
        return NS(execute=dict)

    def append(self, body, **_):
        self.a += body["values"]
        return NS(execute=dict)


def test_apply_receipts_checks_row():
    vals = _vals()
    d = ex.pick_receipts(vals, CODES, DAY)
    d[1]["on"] = True
    m = ex.receipt_moves(d, DAY, date(2026, 12, 30))
    s = Sheet(Надходження=vals)
    assert ex.apply_receipts(s, m) == [] and len(s.w) == 4
    vals[0][0] = ex._serial(DAY)                                         # повтор після часткового запису
    s = Sheet(Надходження=vals)
    assert ex.apply_receipts(s, m) == [] and len(s.w) == 2
    s = Sheet(Надходження=[vals[2]] + vals)                              # рядки зсунулись — не чіпаємо чужі
    assert ex.apply_receipts(s, m) == ["U-40-15", "U-29-70"] and not s.w


def _log(event, code, total):
    return ["", "s1", event, code, "", "", "", total, "", "", "", "", "", "7", ""]


def test_apply_collected_is_repeatable():
    log = [_log("пораховано", "U-40-15", 9), _log("пораховано", "U-40-15", 10), _log("пораховано", "U-29-70", 2)]
    top = [["U-29-70"], ["U-40-15"]]
    c = [{"n": "1", "code": "U-40-15", "qty": 2.0, "on": True, "note": ""},
         {"n": "1", "code": "U-29-70", "qty": 1.0, "on": False, "note": ""}]
    s = Sheet(**{"Інвентаризація": log, "Закуп": top})
    assert ex.apply_collected(s, "s1", c, "Н", 7) == {"U-40-15": (10, 2)}
    assert [x["values"] for x in s.w] == [[[12]]] and s.w[0]["range"].endswith("K3")
    s2 = Sheet(**{"Інвентаризація": log + s.a, "Закуп": top})            # повтор — той самий залишок, не 14
    ex.apply_collected(s2, "s1", c, "Н", 7)
    assert s2.w[0]["values"] == [[12]]
    c[0]["on"] = False                                                   # передумали — повертається полиця
    s3 = Sheet(**{"Інвентаризація": log + s.a, "Закуп": top})
    assert ex.apply_collected(s3, "s1", c, "Н", 7) == {} and s3.w[0]["values"] == [[10]]


def test_dialog_order():
    """Після останньої позиції: зібрані → поставки → підсумок; порожні питання пропускаються."""
    from src.telegram_bot import stocktake_bot as b
    sent = []

    class Msg:
        chat = NS(full_name="Н")

        async def answer(self, text, reply_markup=None):
            sent.append(text)

        async def edit_text(self, text, **k):
            sent.append(text)

        async def edit_reply_markup(self, reply_markup=None):
            sent.append(reply_markup.inline_keyboard[0][0].text)

    async def ans(*a):
        pass

    async def run():
        item = {"code": "U-40-15", "name": "Кушон <15>", "unit": "шт"}
        w = NS(items=[item], done={"U-40-15": {"total": 1}}, test=True, day=DAY, session="s1")
        col = [{"n": "1", "code": "U-40-15", "qty": 1.0, "on": True, "note": "крім спф"},
               {"n": "2", "code": "U-5", "qty": 20.0, "on": True, "note": ""}]        # U-5 не рахували — не питаємо

        async def prep():
            return col, ex.pick_receipts(_vals(), CODES, DAY)
        b.walks[7], b.preps[7] = w, asyncio.create_task(prep())
        m = Msg()
        await b.done(7, m)
        assert "Зібрані" in sent[-1] and "1: крім спф" in sent[-1]
        q = NS(answer=ans, message=m)
        await b.on_extra(7, q, "box", "0")
        assert sent[-1].startswith("⬜️ 1 · U-40-15")
        await b.on_extra(7, q, "box", "0")
        await b.on_extra(7, q, "box", "ok")
        assert "№ 3740" in sent[-1] and "№ 3701" not in sent[-1]
        await b.on_extra(7, q, "box", "ok")                                          # стара картка
        await b.on_extra(7, q, "rcp", "ok")
        assert "Тренування завершено" in sent[-1] and "Кушон &lt;15&gt; — 1 шт" in sent[-1]
        assert 7 not in b.extras
    asyncio.run(run())
