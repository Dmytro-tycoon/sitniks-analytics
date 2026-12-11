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
    assert "чи залишились у вас ще питання?" in sm.render("consult", NOW)[0]
    t, var = sm.render("consult", NOW, "крем з вітаміном К")
    assert var == "consult_p" and "чи бажаєте спробувати крем з вітаміном К?" in t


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
        t = sm.render(v.stop, NOW, calc=v.calc)[0]
        assert "порахувати для вас вартість" in t, q   # «Рахуємо?» і «Порахувати вам?»
    assert "чи оформлюємо для вас замовлення" in sm.render("order", NOW)[0]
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


# ---- розбір 4 чатів власником 10.12 ----

def test_agreed_then_upsell_is_agreed():
    msgs = [_m(30, "Ціна?", True), _m(29.9, "Крем К 50 мл - 1895 грн"), _m(29.5, "Так, бажаю.", True),
            _m(29.4, "Крем з вітаміном К Пакування виробника: 15 мл - 725 грн"), _m(29.3, "Є 15 мл) бажаєте?)"),
            _m(29.2, "Так, лише один флакон.", True),
            _m(29.1, "Якщо бажаєте можемо підібрати гель, тонер, денний крем, щоб у вас був повний догляд для кращого результату 😊")]
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "agreed" and v.chosen == ("15 мл", "725")
    text, var = sm.render("agreed", NOW, "крем з вітаміном К USOLAB", chosen=v.chosen)
    assert var == "agreed" and "оформлюємо для вас крем з вітаміном К USOLAB 15 мл за 725 грн?" in text
    assert "ПІБ, телефон і відділення НП" in text
    assert sm.render("agreed", NOW, None, None, None)[1] == "order"


def test_payment_promised():
    msgs = [_m(30, "Хочу Догляд!", True), _m(29.9, "Розпив: 10 мл - 375 грн 20 мл - 685 грн"),
            _m(29.8, "Який обʼєм порахувати ?)"), _m(29.7, "10 мл", True), _m(29.6, "10 мл - 375 грн"),
            _m(29.5, "Зручно оплатити відразу всю суму на карту чи накладним платежем з передоплатою 200 грн?"),
            _m(29.4, "завтра зроблю оплату всю", True), _m(29.3, "Гаразд 👌"),
            _m(23, "А є маски нічні, колагенові?", True), _m(22.9, "Маска 75 мл - 1750 грн"), _m(22.8, "Або така)")]
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "pay_promised" and v.chosen == ("10 мл", "375")
    assert not any("Маска" in t for t in v.product_texts)
    text, var = sm.render("pay_promised", NOW, "крем Bio Renaturation", chosen=v.chosen)
    assert var == "pay" and "Нагадую про ваше замовлення: крем Bio Renaturation 10 мл — 375 грн" in text
    assert "будь ласка" not in text and "Надіслати вам реквізити для оплати?" in text
    assert sm.render("pay_promised", NOW)[1] == "pay_plain"
    # реквізити вже надіслані — веде менеджерка
    v2 = sm.classify(msgs[:6] + [_m(29.45, "Реквізити: UA123456789012345")] + msgs[6:], UID, False, NOW)
    assert not v2.ok and "реквізити" in v2.reason


def test_unanswered_payment_question_still_skipped():
    v = sm.classify(_chat(["10 мл - 375 грн", "Зручно оплатити на карту чи накладним платежем?"]), UID, False, NOW)
    assert not v.ok and v.stop == "payment"


def test_two_cards():
    msgs = _chat(["Давайте я надішлю вам обʼєми та ціни , і ви оберете )",
                  "КРЕМ Розпив: 10 мл - 375 грн 20 мл - 685 грн Пакування виробника: 15 мл - 765 грн",
                  "Крем для очей Пакування виробника 30 мл - 2165 грн Розпив: 5 мл - 495 грн 10 мл - 995 грн"],
                 client_last="Навіть не знаю як краще")
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "volume" and len(v.cards) == 2
    assert [sm.smallest_any(c) for c in v.cards] == [("10 мл", "375"), ("5 мл", "495")]
    text, var = sm.render("volume", NOW, two=[("крем", "10 мл", "375"), ("крем для очей", "5 мл", "495")])
    assert var == "two" and "крем 10 мл за 375 грн і крем для очей 5 мл за 495 грн" in text


def test_price_only_client_skipped():
    msgs = [_m(50, "Цена 15 мг?", True), _m(49.9, "Крем 15 мл - 725 грн"), _m(49.8, "Хочете, підкажу, чи підійде?"),
            _m(23, "Цена", True), _m(22.9, "Rosac Cream 30 мл 💰 1890 грн"), _m(22.8, "Бажаєте спробувати?)")]
    v = sm.classify(msgs, UID, False, NOW)
    assert not v.ok and v.reason == "лише питала ціну — не розмова"


def test_try_with_card_uses_product():
    assert sm.render("try", NOW, "крему Rosac Cream", None)[1] == "single"
    assert sm.render("try", NOW, None, None)[1] == "try"
    assert sm.smallest_any("Rosac Cream 30 мл 💰 1890 грн") == ("30 мл", "1890")


GEL = ("Нормалізуючий гель для вмивання Bio Intensive Foaming K Cleanser  Делікатний засіб для вмивання з вітаміном К. "
       "🧴Розпив: 50 мл - 339 грн Оригінал пакування: 120 мл - 1025 грн")
TONER = ("Відновлюючий та захисний тонер з Віт К Bio Intensive Barrier K Mist  Тонер з вітаміном К USOLAB "
         "🧴Розпив: 50 мл - 415 грн Оригінал пакування 150 мл - 1375 грн")
CREAM = ("Крем з вітаміном К USOLAB Bio Intensive К Cream  Догляд за шкірою з судинними патологіями "
         "Пакування виробника:  15 мл - 725 грн 50 мл.- 1765 грн.")
SERUM = ("🧴BIO CALMING K AMPOULE ЗАСПОКІЙЛИВА СИРОВАТКА З ВІТАМІНОМ К  ✅Ефективна заспокійлива сироватка "
         "Розпив🧴 15 мл - 882 грн 30 мл - 1765 грн")


def test_set_of_minis():
    msgs = [_m(30, "Вітаю 🤍 Вартість набору- 4745 грн Кожен із засобів можна спробувати в міні обʼємі, надіслати вам?"),
            _m(29, "Так", True)] + [_m(28.9, t) for t in (GEL, TONER, CREAM, SERUM, "Бажаєте порахую набір із міні засобів ?")]
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "try"
    kit = sm.set_offer(v.cards, v.set_ctx)
    assert kit == ("гель 50 мл, тонер 50 мл, крем 15 мл і сироватка 15 мл", "2361", "4745")
    t, var = sm.render(v.stop, NOW, kit=kit)
    assert var == "set" and "разом 2 361 грн замість 4 745" in t
    # дві картки — не набір
    assert sm.set_offer([GEL, TONER], []) is None


def test_offer_from_separate_message():
    card = "✨Відмінності від класичної версії • Три форми вітаміну К замість двох. Кому підійде? Обʼєм та вартість : 50 мл - 1895 грн."
    v = sm.classify(_chat([card, "Є також у форматі 15 мл - 725 грн", "Бажаєте спробувати менший об'єм чи відразу повний? 😊"],
                          client_last="Будь ласка надішліть"), UID, False, NOW)
    assert v.stop == "volume"
    assert sm.block_offer(v.cards, v.manager_texts) == ("15 мл", "725")
    # лише 50 мл — без ціни (власник 10.12)
    assert sm.block_offer([card], [card]) is None


def test_paid_then_delivery_question():
    card = "Нічний крем Smart4Derma 🧴Розпив:  10 мл 219 грн 20 мл 380 грн 30 мл 510 грн 50 мл 640 грн  Оригінал пакування 50 мл - 740 грн"
    msgs = [_m(30, "Маєте такий крем?", True), _m(29.9, "Так, є🙂"), _m(29.9, card), _m(29.8, "Бажаєте?🙂"),
            _m(29.7, "Так 30мл", True), _m(29.6, "Зручно оплатити відразу всю суму на карту чи накладним платежем з передоплатою 200 грн?"),
            _m(29.3, "По передоплаті І візьму 50мл", True), _m(29.2, "На укр пошту відправляєте?", True),
            _m(29.1, "Косметичні засоби відправляємо лише новою поштою."), _m(29.1, "Підходить Вам?")]
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "question" and v.chosen == ("50 мл", "640")
    assert v.question_ctx[0] == "На укр пошту відправляєте?"
    t, var = sm.render(v.stop, NOW, "нічний крем Smart4Derma", None, v.chosen, q="чи підходить вам відправка Новою поштою?")
    assert var == "question_item" and "нічний крем Smart4Derma 50 мл — 640 грн" in t


def test_question_with_rephrase():
    t, var = sm.render("question", NOW, q="протягом дня шкіра більше жирніє чи сушиться?")
    assert var == "question_q" and "будь ласка, протягом дня шкіра" in t


def test_card_question_mark_is_not_manager_question():
    card = ("Medicube Collagen Night Wrapping Mask 💕 Чому варто спробувати? • Інтенсивне зволоження " * 3) + "Ціна та обʼєм : 75 мл - 1750 грн."
    msgs = [_m(30, "10 мл - 375 грн"), _m(29.9, "Зручно оплатити відразу всю суму на карту чи накладним платежем з передоплатою 200 грн?"),
            _m(29.8, "завтра зроблю оплату всю", True), _m(29.7, "Гаразд 👌"),
            _m(29, "А є маски нічні, колагенові?", True), _m(28.9, "Є колагенова маска - плівка"), _m(28.9, card), _m(28.8, "Або така)")]
    v = sm.classify(msgs, UID, False, NOW)
    assert v.stop == "pay_promised"


def test_set_price_only_from_current_offer():
    old = [_m(100, "Вартість набору 4745 грн."), _m(99, "Треба ще подумати", True)]
    s4d = ["Міцелярний очищуючий крем-гель для чутливої та куперозної шкіри, делікатно очищує. 🧴Розпив:  🏷️50 мл 280 грн  🏷️100 мл 490 грн",
           "Зміцнювальний 2х-фазний тонер для чутливої та куперозної шкіри Smart4Derma. 🧴Розпив:  🏷️50 мл 280 грн 🏷️100 мл 490 грн",
           "Нічний крем для чутливої та куперозної шкіри Smart4Derma насичений. 🧴Розпив:  10 мл 210 грн 20 мл 380 грн",
           "Бажаєте спробувати менший обʼєм чи відразу повний ?)"]
    msgs = old + [_m(30, "Ціна такого набору?", True)] + [_m(29.9, t) for t in s4d]
    v = sm.classify(msgs, UID, False, NOW)
    kit = sm.set_offer(v.cards, v.set_ctx)
    assert kit == ("крем-гель 50 мл, тонер 50 мл і крем 10 мл", "770", None), (v.stop, v.reason, kit)


def test_photo_promised():
    msgs = [_m(30, "Хочу Догляд!", True), _m(29.5, "Що турбує?"), _m(29, "Висипи", True),
            _m(28.9, "Зможете надіслати фото шкіри, без макіяжу?"),
            _m(23, "Тоді буду вдома, сфотографую і надішлю", True), _m(22.9, "Гаразд 😊")]
    v = sm.classify(msgs, UID, False, NOW)
    assert v.ok and v.stop == "photo"
    text, var = sm.render("photo", NOW, None, None)
    assert var == "photo" and "фото шкіри без макіяжу" in text
    # фото вже надіслала — не нагадуємо про фото
    msgs2 = msgs[:-1] + [dict(_m(22.95, "", True), attachments=["x.jpg"]), _m(22.9, "Дякую)")]
    assert sm.classify(msgs2, UID, False, NOW).stop != "photo"


def test_set_names_distinct():
    cards = ["Нормалізуючий гель для вмивання Bio Intensive Foaming K Cleanser … Розпив: 50 мл - 339 грн 100 мл - 590 грн",
             "ЗВОЛОЖУЮЧИЙ КРЕМ SPF 50+ Moisturising cream SPF 50+ AG Skin … Розпив: 10 мл - 290 грн 50 мл - 1100 грн",
             "🟣 Заспокійливий ламелярний крем USOLAB Bio Azulene Cica Cream … Розпив: 10 мл - 310 грн 30 мл - 800 грн",
             "Інтенсивний омолоджуючий крем для очей Bio Renaturation Repair Eye Cream … Розпив: 5 мл - 495 грн"]
    names, total, _ = sm.set_offer(cards, [])
    assert names == "гель 50 мл, крем SPF 50+ 10 мл, заспокійливий крем 10 мл і крем для очей 5 мл", names
    assert total == str(339 + 290 + 310 + 495)
