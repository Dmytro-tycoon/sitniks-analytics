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


def test_manager_question_unanswered():
    msgs = _chat(["Крем 50 мл - 1895 грн", "Не зрозуміла вас ) Який саме крем цікавить ?"],
                 client_last="Так, мені цікавий варіант із респікулом.")
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "question"
    assert "відповідь на моє попереднє питання" in sm.render(v.stop, NOW)[0]
    # навіть якщо цін ще не було — нагадуємо про питання, а не «що турбує»
    v2 = sm.classify(_chat(["Протягом дня більш жирніє чи сушиться?"], client_last="Комбінована."), UID, False, NOW)
    assert v2.stop == "question"


def test_ready_to_order():
    for q in ("Рахуємо ?)", "Можна зробити 20+20+10 | Порахувати вам?"):
        v = sm.classify(_chat(["Ціна під описом 10 мл - 375 грн", q], client_last="Под глаза 10 лицо 20"), UID, False, NOW)
        assert v.ok and v.stop == "order", q
        assert "чи оформлюємо для вас замовлення" in sm.render(v.stop, NOW)[0]
    # «Бажаєте порахую набір?» — ще пропозиція, не готове замовлення
    v = sm.classify(_chat(["Гель 50 мл - 339 грн", "Бажаєте порахую набір із міні засобів ?"]), UID, False, NOW)
    assert v.stop == "try"


def test_refusal_in_recent_messages_and_word_boundary():
    msgs = [_m(30, "Ціна набору", True), _m(29.9, "Вартість: 4745 грн | Бажаєте?"),
            _m(29.8, "Напишіть мені коли буде якась акційна пропозиція. Зараз задорого", True),
            _m(29.7, "Можливо, бажаєте спробувати ці засоби на розпив?"),
            _m(29.6, "Думаю що на розпив замало", True), _m(29.5, "❤️")]
    assert sm.classify(msgs, UID, False, NOW).reason.startswith("клієнтка")
    assert not sm.NO.search("Ще мене цікавлять ось такі крема. Є в наявності?")


def test_prices_without_dash():
    t = "🧴Розпив:  10 мл  230 грн 20 мл  420 грн 30 мл 560 грн  Оригінал пакування 50 мл - 800 грн"
    assert sm.smallest_offer([t]) == ("10 мл", "230")
