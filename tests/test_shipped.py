from datetime import datetime

import pytz

from src.followup.shipped import ALREADY, build_text

KY = pytz.timezone("Europe/Kiev")


def test_text():
    t = build_text(["20451609822755"], KY.localize(datetime(2026, 12, 8, 10, 0)))
    assert t == "Доброго дня 🤗\nВаше замовлення відправлено✅\nНомер ТТН: 20451609822755\nОчікуйте😊 Гарного дня ❤️"
    t = build_text(["1", "2"], KY.localize(datetime(2026, 12, 8, 19, 0)))
    assert t.startswith("Доброго вечора") and "Номери ТТН: 1, 2" in t and "Гарного вечора" in t


def test_already_written_by_manager():
    assert ALREADY.search("Доброго дня 🤗 Ваше замовлення відправлено✅ Очікуйте😊 Гарного дня ❤️")
    assert ALREADY.search("Вітаю ) Ваше замовлення відправлено✅")
    assert not ALREADY.search("Оформили замовлення ✅ Відправка 1-3 робочих дні ✅ Очікуйте на повідомлення про відправку 🤍")
    assert not ALREADY.search("І хочу попередити що на відправку очікувати 3-5 робочих днів")
