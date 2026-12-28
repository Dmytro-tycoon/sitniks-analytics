from datetime import datetime
from src.purchasing.stock_auto import ItemMap, serial_to_dt, volume_ml, KYIV


def _rows():
    return [
        {"row": 2, "type": "розпив", "code": "U-5", "skus": ["U-5-10", "U-5-20"]},
        {"row": 3, "type": "пакування", "code": "U-5-50", "skus": ["U-5-50"]},
        {"row": 4, "type": "розпив", "code": "S4-27", "skus": ["S4-27", "S4-28"]},
    ]


def test_serial_to_dt_end_of_day():
    # 46000 = 09.12.2025 → «після цього дня» = 10.12 00:00 Київ
    assert serial_to_dt(46000) == datetime(2025, 12, 10, tzinfo=KYIV)
    assert serial_to_dt("04.12.2026") == datetime(2026, 12, 5, tzinfo=KYIV)
    assert serial_to_dt("") is None


def test_volume_from_title_or_sku():
    assert volume_ml("S4-28", "НЕВАГОМИЙ КРЕМ-ГЕЛЬ SPF50 Об'єм - 20, Бренд - S4Derma") == 20
    assert volume_ml("U-5-20", "Крем ..., 20 мл (sku-U-5-20)") == 20
    assert volume_ml("U-5-10", "Крем без обʼєму") == 10


def test_item_map_pack_decant_unknown():
    m = ItemMap(_rows())
    assert m.resolve("U-5-50", "Крем, 50 мл") == ("U-5-50", 1.0)          # пакування — штуки
    assert m.resolve("U-5-20", "Крем, 20 мл") == ("U-5", 20.0)            # розпив — мл
    assert m.resolve("S4-28", "КРЕМ Об'єм - 20, Бренд - S4Derma") == ("S4-27", 20.0)
    assert m.resolve("U-5-15", "Крем, 15 мл") is None                     # невідомий об'єм — не вгадуємо
    assert "U-5-15" in m.unknown


def test_split_receipts_in_transit():
    from datetime import datetime
    from src.purchasing.stock_auto import KYIV, serial_to_dt, split_receipts
    inv = {"A": serial_to_dt("15.12.2026")}
    rc = [{"code": "A", "qty": q, "day_end": serial_to_dt(d)} for q, d in
          ((1, "15.12.2026"), (2, "16.12.2026"), (4, "17.12.2026"), (8, "18.12.2026"))]
    assert split_receipts(rc, inv, datetime(2026, 12, 17, 4, 40, tzinfo=KYIV)) == {"A": (6.0, 8.0)}


def test_open_jars():
    from datetime import datetime, timedelta
    from src.purchasing.stock_auto import open_jars
    d = datetime(2026, 12, 15)
    day = lambda n: d + timedelta(days=n)  # noqa: E731
    # приклад власника: 5 банок по 100 мл, розпив 160 мл → 3 цілі + 40 мл у відкритій
    assert open_jars(0, [(day(1), -100), (day(2), -60)], 100, 5, d) == (2, 2)
    # спершу йде відкрита банка
    assert open_jars(50, [(day(1), -50)], 100, 5, d) == (0, 0)
    assert open_jars(50, [(day(1), -60)], 100, 5, d) == (1, 1)
    # пізніше надходження великої банки не «закриває» вже відкриту
    assert open_jars(0, [(day(1), -20), (day(3), 250)], 100, 5, d) == (1, 1)
    # цілих немає — не вигадуємо
    assert open_jars(0, [(day(1), -20)], 100, 0, d) == (0, 0)
    # цілі перераховані пізніше: відкрита раніше банка вдруге не списується
    assert open_jars(0, [(day(1), -20)], 100, 5, day(2)) == (1, 0)


def test_done_dt_pickup_without_completed_at():
    from src.purchasing.stock_auto import done_dt, iso_dt
    early, late = "2026-12-24T10:01:44.226Z", "2026-12-26T08:00:00.000Z"
    assert done_dt({"completedAt": None, "updatedAt": late, "delivery": {"updatedAt": early}}) == iso_dt(early)
    assert done_dt({"completedAt": late, "updatedAt": early}) == iso_dt(late)
    assert done_dt({"updatedAt": early, "delivery": None}) == iso_dt(early)
    assert done_dt({}) is None
