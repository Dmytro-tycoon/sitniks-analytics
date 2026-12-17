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
