from datetime import datetime, timedelta

import pytz

from src.followup import silent_mid as sm

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=pytz.utc)   # 11:00 Київ
UID = "u1"


def _m(h_ago, text, client=False, mgr="Даша"):
    return {"createdAt": (NOW - timedelta(hours=h_ago)).isoformat(), "text": text,
            "sentBy": UID if client else "page", "managerName": None if client else mgr}


def _chat(last_mgr, client_last="Так, цікаво", gap=22):
    return [_m(30, "Хочу Догляд!", True), _m(29.5, "Вітаю 🤍"), _m(gap + 1, client_last, True)] + \
           [_m(gap, t) for t in last_mgr]


def test_try_candidate():
    v = sm.classify(_chat(["Крем 30 мл - 2165 грн", "Бажаєте спробувати?"]), UID, False, NOW)
    assert v.ok and v.stop == "try"


def test_volume_offer_and_text():
    msgs = _chat(["Пакування 30 мл - 2165 грн Розпив: 5 мл - 495 грн 10 мл - 995 грн", "З яких об'ємів бажаєте розпочати?"])
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "volume"
    offer = sm.smallest_offer(v.manager_texts)
    assert offer == ("5 мл", "495")
    text, var = sm.render("volume", NOW, "крему Bio Renaturation Repair", offer)
    assert var == "volume" and "щодо крему Bio Renaturation Repair" in text and "5 мл за 495 грн" in text
    # без назви — «чи вдалося визначитися»
    assert sm.render("volume", NOW, None, offer)[1] == "try"


def test_consult_text_generic():
    msgs = _chat(["Так, це тонік )"], client_last="Гідро міст — це тонік?")
    msgs.insert(2, _m(29, "Гідро міст 100 мл - 890 грн"))
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "consult"
    assert "щодо догляду?" in sm.render("consult", NOW)[0]


def test_skips():
    assert sm.classify(_chat(["Бажаєте?"], client_last="Я подумаю"), UID, False, NOW).reason.startswith("клієнтка")
    assert sm.classify(_chat(["UA543052990000026004041607052", "Після оплати надішліть скрін"]), UID, False, NOW).stop == "payment"
    assert not sm.classify(_chat(["1. Який у Вас тип шкіри?"]), UID, False, NOW).ok
    assert sm.classify(_chat(["Бажаєте?"], gap=5), UID, False, NOW).reason.startswith("ще рано")
    assert sm.classify(_chat(["Бажаєте?"]), UID, True, NOW).reason == "має замовлення"
    # лише кнопка реклами
    only = [_m(30, "Хочу Догляд!", True), _m(29, "Зможете відповісти на кілька питань?")]
    assert not sm.classify(only, UID, False, NOW).ok
    # менеджерка вже нагадала
    rem = _chat(["Бажаєте спробувати?"]) + [_m(10, "Нагадую про наш догляд 🙂")]
    assert sm.classify(rem, UID, False, NOW).reason == "менеджерка вже нагадала"
    # вікно IG закрите
    old = [_m(160, "Хочу Догляд!", True), _m(159, "Вітаю 🤍"), _m(151, "Так", True), _m(150, "Бажаєте?")]
    assert sm.classify(old, UID, False, NOW).reason == "вікно Instagram закрите"


def test_evening_hello():
    assert sm.render("try", NOW.replace(hour=17))[0].startswith("Доброго вечора")


def test_polite_closure_is_no():
    for t in ("Зрозуміла, дякую", "Дякую, але це не те, що мамі сподобається"):
        assert sm.classify(_chat(["Ось ціни 10 мл - 463 грн"], client_last=t), UID, False, NOW).reason.startswith("клієнтка")


def test_single_volume_text():
    assert sm.smallest_offer(["Пакування виробника 50 мл - 800 грн"]) is None
    text, var = sm.render("volume", NOW, "флюїду «Азеламід»", None)
    assert var == "single" and "оформлю його для вас або підберу схожий засіб" in text


def test_need_info_before_recommendation():
    msgs = [_m(30, "Хочу Догляд!", True), _m(29.8, "Зможете відповісти на декілька уточнюючих питань щодо шкіри?"),
            _m(29.7, "Будь ласка, запитуйте.", True), _m(29.6, "1. Який у Вас тип шкіри?"),
            _m(29.5, "Нормальна.", True), _m(29.4, "🙂чекаю ще інформацію")]
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "need_info"
    text, var = sm.render(v.stop, NOW)
    assert var == "need_info" and "Зорієнтуйте, будь ласка, які основні проблеми вас турбують?" in text
