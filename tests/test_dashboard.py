"""python -m pytest tests/test_dashboard.py"""
import asyncio
import time
from datetime import date, timedelta

import pytest
from aiohttp.test_utils import TestClient, TestServer
from aiohttp import web as aio

from src.dashboard import data as D, web as W
from src.dashboard.page import money, pct, render

CFG = {"rnp_sheet": "x", "goal": 200000, "net": {"2026-11": 100000}, "model": {"variable": .1, "fixed": 100000, "gift_back": 0},
       "debt_model": {"variable": .1, "fixed": 90000, "family": 90000, "cap": 60000}, "debt": {"total": 50000, "date": "2026-11-30"}}  # вигадані


def days(a, n, to=60000, m=30000, ad=12000):
    z = {"to": to, "m": m, "ad": ad, "n": 30, "rep": 14, "lead": 180}
    ch = {"ig": .7, "fb": .15, "site_fb": .05, "site_g": .05, "site": .05}
    return {a + timedelta(i): {"all": dict(z), **{c: {k: v * p for k, v in z.items()} for c, p in ch.items()}} for i in range(n)}


def sheet(filled):
    v = [[0] * 200 for _ in range(60)]
    for d in range(1, 32):
        c = 6 * d
        v[37][c] = d
        if d <= filled:
            for r, x in ((40, 100), (42, 50), (55, 20), (46, 3)):
                v[r - 1][c] = x
            v[39][c - 5] = 70
    return v


def test_parse_month():
    r = D.parse_month(sheet(3), 2026, 12, date(2026, 12, 4))
    assert len(r) == 3 and r[date(2026, 12, 2)]["all"]["m"] == 50 and r[date(2026, 12, 2)]["ig"]["to"] == 70


def test_old_year_tab_ignored():
    assert D.parse_month(sheet(31), 2027, 1, date(2027, 1, 5)) == {}


def test_day_without_ads_is_not_ready():
    x = days(date(2026, 11, 1), 46)
    x[date(2026, 12, 16)]["all"]["ad"] = 0
    b = D.build(x, [], CFG, date(2026, 12, 17))
    assert b["D"] == date(2026, 12, 15) and b["late"] and b["now"]["days"] == 15 and b["was"]["days"] == 15


def test_forecast_and_debt():
    now = {"to": 100000, "m": 60000, "ad": 20000, "days": 10}
    assert D.forecast(now, 30, CFG["model"]) == pytest.approx(-10000)
    assert D.forecast({**now, "days": 3}, 30, CFG["model"]) is None
    assert D.for_debt({"to": 70000, "m": 40000, "ad": 20000, "days": 7}, CFG["debt_model"]) == 0
    assert D.for_debt({"to": 700000, "m": 400000, "ad": 100000, "days": 7}, CFG["debt_model"]) == 2000


def test_window_and_grade():
    r = [{"day": f"2026-12-{i:02}", "metric": "x", "num": i > 5, "den": 2} for i in range(1, 11)]
    assert D.window(r, "x", 5)["v"] == .5 and D.window(r, "x", 5, 1)["v"] == 0 and D.window(r, "y", 5) is None
    assert [D.grade(v, 3, 2.5) for v in (3, 2.6, 2.4, None)] == ["ok", "warn", "bad", "wait"]
    assert D.grade(.01, .015, .02, False) == "ok" and D.grade(.03, .015, .02, False) == "bad"


@pytest.mark.parametrize("today,n", [(date(2026, 12, 2), 32), (date(2026, 12, 17), 47), (date(2027, 1, 1), 62)])
def test_render_edges(today, n):
    b = D.build(days(date(2026, 11, 1), n), [], CFG, today)
    h = render(b)
    assert "None" not in h and "nan" not in h and h.count("<section") == h.count("</section>") and len(D.actions(b)) <= 3


def test_format():
    assert money(123456) == "123 тис. ₴" and money(3125) == "3 125 ₴" and pct(.146) == "14,6%" and pct(.2) == "20%"


def test_access(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:test")
    monkeypatch.setenv("DASHBOARD_USERS", "777")
    monkeypatch.setattr(D, "fetch", lambda: D.build(days(date(2026, 11, 1), 46), [], CFG, date(2026, 12, 17)))
    assert W.check("link", W.make("link", 777, 60)) == 777
    assert W.check("cookie", W.make("link", 777, 60)) is None      # посилання не підходить як cookie
    assert W.check("link", W.make("link", 777, -1)) is None        # строк минув
    assert W.check("link", W.make("link", 5, 60)) is None          # не в списку
    assert W.check("link", f"777.{int(time.time()) + 99}.{'0' * 64}") is None and W.check("link", "777.²." + "й") is None

    async def go():
        app = aio.Application()
        W.register(app)
        async with TestClient(TestServer(app)) as c:
            assert (await c.get("/dashboard")).status == 403
            assert (await c.get("/dashboard/login?t=bad")).status == 403
            r = await c.get("/dashboard/login", params={"t": W.make("link", 777, 60)})
            t = await r.text()
            assert r.status == 200 and "Місяць іде" in t and r.headers["Cache-Control"] == "no-store"
    asyncio.run(go())


def test_product_grouping():
    from src.satisfaction.daily import product_base as b, product_day
    assert b("U-5-20") == b("U-5-100") == "U-5" and b("AG-1-50") == "AG-1" and b("R-33", "Моделююча маска") != b("R-33-10", "Заспокійлива маска")
    assert b("S4-27", "НЕВАГОМИЙ КРЕМ-ГЕЛЬ SPF50 Об'єм - 10, Бренд - S4Derma") == b("S-11-50", "О-П НЕВАГОМИЙ КРЕМ-ГЕЛЬ SPF50 Smart4Derma, 50 мл")
    assert b("S4-87", "Молочко Об'єм - 50") != b("S-4-50", "Щось інше, 50 мл")
    o = {"products": [{"title": "К, 10 мл", "productVariation": {"sku": "U-5-10"}, "offerPriceDiscount": 100, "costPrice": 40, "quantity": 2},
                      {"title": "К, 20 мл", "productVariation": {"sku": "U-5-20"}, "offerPriceDiscount": 150, "costPrice": 50, "quantity": 1},
                      {"title": "Подарунок", "productVariation": {"sku": "U-9-5"}, "offerPriceDiscount": 0, "quantity": 1}]}
    assert product_day([o]) == {"U-5": [1, 350, 220, "К, 10 мл"]}


def prod(n_days, f):
    end = date(2026, 12, 15)
    return [{"day": (end - timedelta(k)).isoformat(), "vals": f(k)} for k in range(n_days)]


def test_locomotives():
    f = lambda k: {"A": [7, 700, 300, "A"], "B": [1, 100, 50, "B"], "C": [0 if 14 <= k < 21 else 2, 100, 50, "C"], "D": [2 if k < 21 else 0, 100, 50, "D"]}
    r = D.locomotives(prod(90, f))
    assert [i["key"] for i in r["items"]] == ["A", "B"] and r["big"] == 1 and r["was"] == 3  # 4 тижні тому C ще не мав провалу
    assert [i["key"] for i in r["next"]] == ["C", "D"]  # C мав тиждень без продажів, D — новий
    assert D.locomotives(prod(40, f)) is None and D.locomotives([]) is None


def test_budget_tips():
    r = {b["key"]: b for b in D.budget(days(date(2026, 11, 1), 46), date(2026, 12, 16))}
    assert r["all"]["now"] == 12000 and r["site"]["now"] == pytest.approx(1800) and r["ig"]["tip"][0] == "warn" and r["site"]["tip"][0] == "warn"
    r = {b["key"]: b for b in D.budget(days(date(2026, 11, 1), 46, m=15000), date(2026, 12, 16))}
    assert r["ig"]["tip"][0] == r["site"]["tip"][0] == "bad"


def test_render_growth():
    b = D.build(days(date(2026, 11, 1), 46), [], {**CFG, "growth": {"budget_day": 16000, "pay": 2.75, "loco": 20, "big": 3}}, date(2026, 12, 17),
                prod(90, lambda k: {"X-1": [8, 700, 300, "О-П <b>Крем</b>, 50 мл"]}))
    h = render(b)
    assert "Ціль 16 000 ₴" in h and "<b>Крем" not in h and "великих 1 з 3" in h


def cohort(a, n, num=1000, den=2, rep=1, vals=None):
    out = []
    for i in range(n):
        d = (a + timedelta(i)).isoformat()
        out += [{"day": d, "metric": "ltv90", "num": num, "den": den, "vals": None}, {"day": d, "metric": "repeat90", "num": rep, "den": den, "vals": None},
                {"day": d, "metric": "first90", "num": 0, "den": den, "vals": vals or {"A-1": [2, 1, "<b>Крем</b> А"], "B-1": [1, 0, "Крем Б"], "C-1": [0 if i else 5, 0, "мало"]}}]
    return out


def test_new_client_only_mature_months():
    rows = cohort(date(2026, 3, 1), 200)  # 01.03–16.09: вересень неповний
    r = D.new_client(rows, {f"2026-{m:02}": 10000 for m in range(3, 10)})
    assert [m["m"] for m in r["months"]] == [f"2026-{m:02}" for m in range(3, 9)]
    assert r["now"]["v"] == pytest.approx(92000 / 30000) and r["now"]["margin"] == 500 and r["was"]["a"] == "2026-03"
    assert D.new_client(rows, {}) is None and D.new_client([], {"2026-08": 1}) is None


def test_first_products_and_render():
    rows = cohort(date(2026, 3, 1), 200)
    r = D.first_products(rows)
    assert [i["key"] for i in r["top"]] == ["A-1"] and [i["key"] for i in r["low"]] == ["B-1"] and r["avg"] == .5
    b = D.build(days(date(2026, 11, 1), 46), [], CFG, date(2026, 12, 17), None, rows, {f"2026-{m:02}": 10000 for m in range(3, 10)})
    h = render(b)
    assert "Після якого товару" in h and "<b>Крем" not in h and "3,1 ₴" in h and h.count("<section") == h.count("</section>")


def test_repeat_orders():
    r = D.repeat_orders(days(date(2026, 11, 1), 46), date(2026, 12, 16))
    assert r["all"] == {"now": 14 * 16, "pace": 14 * 31, "same": 14 * 16, "prev": 14 * 30}
    assert sum(r[c]["now"] for c in ("ig", "fb", "site")) == pytest.approx(14 * 16)
    assert D.repeat_orders(days(date(2026, 12, 1), 3), date(2026, 12, 3))["all"] == {"now": 42, "pace": None, "same": None, "prev": None}


def test_by_channel():
    def rows(n, a, k):
        return [{"day": (a + timedelta(i)).isoformat(), "metric": f"{m}{n}{c}", "num": v, "den": 2, "vals": None}
                for i in range(k) for c in ("", "_ig", "_fb", "_site") for m, v in (("ltv", 2400), ("repeat", 1))]
    d = days(date(2026, 9, 1), 100)
    r = D.by_channel(rows(30, date(2026, 9, 25), 40), d)
    assert r["n"] == 30 and r["a"] == date(2026, 10, 1)  # до 01.10 реклама по каналах неповна
    assert r["rows"]["fb"]["cost"] == pytest.approx(900) and r["rows"]["fb"]["v"] == pytest.approx(2400 / 1800) and r["rows"]["site"]["back"] == .5
    assert D.by_channel(rows(30, date(2026, 10, 1), 40) + rows(90, date(2026, 10, 1), 31), d)["n"] == 90
    assert D.by_channel([], d) is None


def test_parse_ads_month():
    v = [["Статті", "Усього", "", "Січень 2026", "", "Лютий 2026"], ["Інтернет-реклама", -300, "", -100, .2, -200.5]]
    assert D.parse_ads_month(v) == {"2026-01": 100, "2026-02": 200.5} and D.parse_ads_month([]) == {}


def test_regulars_charts():
    from src.dashboard.charts import regulars
    m = [{"m": f"{y}-{k:02}", "rep": 10 * k, "reg": 100 + k, "first": 5, "back": 2, "lost": 6, "g": [50, 40, 10 + k], "s": [5 * k, 3 * k, 2 * k]} for y in (2025, 2026) for k in range(1, 13)]
    assert regulars(None) == "" and regulars({"day": date(2025, 1, 5), "months": m[:1]}) == ""
    h = regulars({"day": date(2026, 12, 27), "months": m})
    assert h.count("<svg") == h.count("</svg>") == 10 and "листопад" in h and "(по 27.12)" in h and "<script" not in h
    assert "грудень, рік" in regulars({"day": date(2026, 12, 31), "months": m}).replace("покупок, ", "")
    p = render(D.build(days(date(2026, 11, 1), 46), [], CFG, date(2026, 12, 17), regulars={"day": date(2026, 12, 16), "months": m}))
    assert "Прийшли і відпали" in p and p.count("<section") == p.count("</section>")
