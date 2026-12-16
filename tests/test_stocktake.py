from datetime import date, datetime
from src.purchasing import stocktake as st
from src.purchasing.stock_auto import KYIV


def _it(code, decant=True, vol=250, mx=500, only=False, own=()):
    return {"row": 2, "code": code, "name": code, "decant": decant, "unit": "мл" if decant else "шт", "max": mx,
            "vol": vol if decant else 0, "vols": [vol] if decant and not only else [], "only_shared": only,
            "own_row": list(own), "prev": ["", ""], "calc": None}


def test_parse_number():
    ok = {"3": 3, " 3 шт": 3, "120 мл": 120, "2,5": 2.5, "0": 0}
    assert {k: st.parse_number(k) for k in ok} == ok
    assert all(st.parse_number(x) is None for x in ("-1", "три", "2 і 3", "", None, "1 2"))


def test_walk_decant_pack_back_skip():
    w = st.Walk([_it("A"), _it("B", decant=False, mx=10), _it("C", vol=70, only=True)], "s", date(2026, 12, 16))
    assert w.step == "whole" and w.answer(2.5) == "bad"
    assert w.answer(3) == "ask" and w.step == "open"
    assert w.answer(125)["total"] == 875          # 3 × 250 + ½
    assert w.answer(4)["total"] == 4               # пакування — одразу далі
    assert w.item["code"] == "C" and w.step == "open"
    w.back()
    assert w.item["code"] == "B" and "B" not in w.done
    assert w.answer(5)["total"] == 5
    w.skip()
    assert w.item is None and w.done["C"] is None


def test_other_volume_and_confirm():
    w = st.Walk([_it("A", own=[15]), _it("B", decant=False, mx=10)], "s", date(2026, 12, 16))
    w.answer(1)
    w.step = "vol"
    assert w.answer(15) == "own"
    assert w.answer(100) == "ask" and w.step == "whole" and w.vol == 100
    w.answer(2)
    r = w.answer(30)
    assert r["total"] == 480 and st.lots_text(r) == "480 мл (1 × 250 мл + 2 × 100 мл + відкрита 30 мл)"
    assert w.answer(40) == "ask" and w.step == "confirm" and w.item["code"] == "B"   # 40 замість 4
    w.back()
    assert w.step == "whole" and w.item["code"] == "B"
    w.answer(40)
    assert w.accept()["total"] == 40


def test_resume_and_access():
    log = [["", "", "доступ", *[""] * 10, "7", ""],
           ["", "2026-12-16 10:00:00", "старт", *[""] * 10, "7", ""],
           ["", "2026-12-16 10:00:00", "пораховано", "A", *[""] * 9, "7", ""],
           ["", "2026-12-16 10:00:00", "пропущено", "B", *[""] * 9, "7", ""]]
    now = datetime(2026, 12, 16, 12, tzinfo=KYIV)
    ses, done = st.unfinished(log, 7, now)
    assert set(done) == {"A", "B"} and done["B"] is None
    w = st.Walk([_it("A"), _it("B"), _it("C")], ses, now.date(), done=done)
    assert w.item["code"] == "C"
    assert st.unfinished(log, 8, now) is None
    assert st.unfinished(log + [["", ses, "кінець", *[""] * 10, "7", ""]], 7, now) is None
    assert st.allowed_ids(log) == {7}
    assert st.allowed_ids(log + [["", "", "без доступу", *[""] * 10, "7", ""]]) == set()
