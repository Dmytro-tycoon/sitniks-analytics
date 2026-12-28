from datetime import date, datetime

from src.satisfaction.daily import KYIV, first_reply_min, in_work, is_sale, n_products, repeat_result


def order(at, status="Виконано", name="Іванна Тест", skus=("U-5-20",)):
    return {"createdAt": at, "status": {"title": status}, "client": {"fullname": name},
            "products": [{"productVariation": {"sku": s}, "offerPriceDiscount": 100} for s in skus]}


def test_repeat_only_first_purchase_day():
    h = [order("2026-09-01T10:00:00Z", skus=("A", "B")), order("2026-10-05T10:00:00Z")]
    assert repeat_result(h, date(2026, 9, 1), 90) == {"repeat": True, "items": 2}
    assert repeat_result(h, date(2026, 9, 1), 30)["repeat"] is False
    assert repeat_result(h, date(2026, 10, 5), 90) is None  # це вже друга покупка


def test_repeat_ignores_cancelled_staff_and_same_day():
    h = [order("2026-09-01T10:00:00Z"), order("2026-09-01T15:00:00Z"), order("2026-09-20T10:00:00Z", status="Відмовилась ")]
    assert repeat_result(h, date(2026, 9, 1), 90)["repeat"] is False
    assert not is_sale(order("2026-09-01T10:00:00Z", name="Тумаш Вікторія"))


def test_repeat_kyiv_day():
    # 22:30 UTC 31.08 = 01:30 01.09 за Києвом
    assert repeat_result([order("2026-08-31T22:30:00Z")], date(2026, 9, 1), 90) is not None


def test_gift_not_counted():
    o = order("2026-09-01T10:00:00Z", skus=("A",))
    o["products"].append({"productVariation": {"sku": "GIFT"}, "offerPriceDiscount": 0})
    assert n_products([o]) == 1


def test_work_hours():
    t = lambda h, m: KYIV.localize(datetime(2026, 12, 1, h, m))
    assert not in_work(t(7, 29)) and in_work(t(7, 30)) and in_work(t(22, 59)) and not in_work(t(23, 0))


def test_first_reply():
    ms = [{"createdAt": "2026-12-01T10:00:00Z", "sentBy": "1"}, {"createdAt": "2026-12-01T10:01:00Z", "sentBy": "1"},
          {"createdAt": "2026-12-01T10:04:00Z", "sentBy": "9", "managerName": "Даша"}]
    assert first_reply_min(ms, "1")[1] == 4
    assert first_reply_min(ms[:2], "1")[1] is None


def test_missed_nights():
    from datetime import timedelta

    from src.satisfaction.daily import missed
    today = date(2026, 12, 17)
    all_ = {(today - timedelta(days=k + 1)).isoformat() for k in range(1, 8)}
    assert missed("reply", today, all_) == []
    assert missed("reply", today, all_ - {"2026-12-15"}) == [date(2026, 12, 16)]
    assert len(missed("reply", today, set())) == 2


def test_first_day_skips_cancelled():
    from src.satisfaction.daily import first_day
    h = [order("2026-08-01T10:00:00Z", status="Відмінено"), order("2026-09-01T10:00:00Z"), order("2026-10-01T10:00:00Z")]
    assert first_day(h) == date(2026, 9, 1)


def test_cohort_rows():
    from src.satisfaction.daily import cohort_rows
    a = order("2026-09-01T10:00:00Z", skus=("U-5-20", "U-5-50"))
    for p in a["products"]:
        p.update(costPrice=40, quantity=1)
    a["products"].append({"productVariation": {"sku": "GIFT"}, "offerPriceDiscount": 0, "costPrice": 30, "quantity": 1})
    b, late = order("2026-11-30T10:00:00Z"), order("2026-12-05T10:00:00Z")
    a["totalPriceDiscount"] = 190  # 200 мінус знижка на замовлення
    for o in (b, late):
        o["totalPriceDiscount"] = 200
        o["products"][0].update(costPrice=50, quantity=2)
    old = [order("2026-01-01T10:00:00Z"), order("2026-09-01T10:00:00Z")]
    a["managerComment"] = "Сайт skin-one.com.ua\nРеклама: meta / x"
    r = {x["metric"]: x for x in cohort_rows(date(2026, 9, 1), [[a, b, late], old])}
    ltv, first = r["ltv90"], r["first90"]
    assert r["ltv90_site"]["num"] == ltv["num"] and r["repeat90_site"]["num"] == 1 and r["ltv90_ig"]["den"] == 0
    assert (ltv["num"], ltv["den"]) == (80 + 100, 1)  # 91-й день і пізніше не рахуємо; давня клієнтка не нова
    assert first["vals"]["U-5"][:2] == [1, 1] and "GIFT" not in first["vals"]


def test_channel():
    from src.satisfaction.daily import channel
    t = lambda title, c="": channel({"salesChannel": {"title": title} if title else None, "managerComment": c})
    assert t("skin.one.ua Tik-Tok") == t(None) == "ig" and t("Анастасія Ємець - косметолог-естетист") == "fb" and t("SKIN.ONE Viber") == "site"
    assert t(None, "Сайт skin-one.com.ua Реклама: google / cpc") == "site" and t("skin.one.ua Tik-Tok", "Сайт skin-one.com.ua Реклама: instagram / bio") == "ig"


def test_network_failure_is_retried(monkeypatch):
    import asyncio
    import httpx
    import pytest
    from src.satisfaction import daily as d
    monkeypatch.setattr(d, "RETRY_WAIT", (0, 0))
    calls = []

    async def flaky(sc, today):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectTimeout("")
        return ["ok"]
    assert asyncio.run(d._with_retry(flaky, None, None)) == ["ok"] and len(calls) == 3

    async def broken(sc, today):
        calls.append(1)
        raise KeyError("x")
    calls.clear()
    with pytest.raises(KeyError):
        asyncio.run(d._with_retry(broken, None, None))
    assert len(calls) == 1


def test_regular_months():
    from src.satisfaction.daily import REG_EPOCH, regular_months
    n = lambda *a: (date(*a) - REG_EPOCH).days
    r = regular_months({"a": [n(2024, 8, 5), n(2024, 9, 5), n(2025, 2, 10)], "b": [n(2024, 8, 1), n(2024, 8, 1)], "c": [n(2024, 8, 1), n(2025, 3, 9)]}, date(2025, 2, 15))
    m = {x["m"]: x for x in r}
    assert list(m)[0] == "2024-08" and list(m)[-1] == "2025-02" and len(r) == 7
    assert (m["2024-09"]["rep"], m["2024-09"]["reg"], m["2024-09"]["first"]) == (1, 1, 1)
    assert m["2024-11"]["reg"] == 1 and (m["2024-12"]["lost"], m["2024-12"]["reg"]) == (1, 0)
    assert (m["2025-02"]["back"], m["2025-02"]["first"], m["2025-02"]["g"], m["2025-02"]["s"]) == (1, 0, [0, 1, 0], [0, 1, 0])
    for p, x in zip(r, r[1:]):
        assert p["reg"] + x["first"] + x["back"] - x["lost"] == x["reg"] == sum(x["g"]) and x["rep"] == sum(x["s"])


def test_merge_buyers():
    import pytest

    from src.satisfaction.daily import REG_EPOCH, buyer_key, merge_buyers
    n = lambda *a: (date(*a) - REG_EPOCH).days
    o = lambda at, st="Виконано": {**order(at, st), "client": {"fullname": "Іванна", "phone": "+380671112233"}}
    k = buyer_key("671112233", "s")
    st = {"salt": "s", "c": {k: [n(2026, 1, 5), n(2026, 12, 3)]}}
    got = merge_buyers(st, [o("2026-12-10T10:00:00Z"), o("2026-12-03T10:00:00Z", "Відмінено")], date(2026, 12, 1))
    assert got["c"] == {k: [n(2026, 1, 5), n(2026, 12, 10)]} and "671112233" not in str(got)
    with pytest.raises(RuntimeError):
        merge_buyers(st, [], date(2026, 12, 1))
