from datetime import datetime, timedelta

import pytz

from src.followup.after_delivery import build_text, kind_of, plan_slot

KY = pytz.timezone("Europe/Kiev")


def k(y, mo, d, h, mi=0):
    return KY.localize(datetime(y, mo, d, h, mi)).astimezone(pytz.utc)


def o(*titles, gift=False):
    items = [{"title": t, "price": 500, "offerPriceDiscount": 500} for t in titles]
    if gift:
        items.append({"title": "Маска у подарунок", "price": 0, "offerPriceDiscount": 0})
    return {"offers": items}


def test_kinds():
    assert kind_of("Відновлююча Biohydrating Distress Mask Usolab, 20 мл")[0] == "маска"
    assert kind_of("Крем під очі з пептидами Smart4Derma, 30 мл")[0] == "крем для очей"
    assert kind_of("НЕВАГОМИЙ КРЕМ-ГЕЛЬ SPF50")[0] == "сонцезахисний крем"


def test_texts():
    t1 = build_text(o("Biohydrating Distress Mask Usolab", gift=True), "morning")
    assert "як вам маска?" in t1 and "чи комфортна по текстурі" in t1 and t1.startswith("Доброго дня")
    t2 = build_text(o("Крем Bio Repair Cream", "Сироватка Azulene Serum"), "evening")
    assert "як вам крем і сироватка?" in t2 and t2.startswith("Доброго вечора")
    t3 = build_text(o("Крем A", "Крем B", "Тонер C"), "morning")
    assert "домашній догляд" in t3


def test_slots():
    rec = k(2026, 12, 3, 14)
    # вікно відкрите до післязавтра → наступного ранку
    assert plan_slot(rec, rec - timedelta(days=2), k(2026, 12, 4, 11, 30))[0] == "morning"
    assert plan_slot(rec, rec - timedelta(days=2), k(2026, 12, 3, 19, 5))[0] is None
    # вікно закривається вночі → вечір дня отримання
    cl = k(2026, 12, 3, 23) - timedelta(days=6) + timedelta(minutes=60)  # дедлайн 23:00 3.12
    assert plan_slot(rec, cl, k(2026, 12, 3, 19, 5))[0] == "evening"
    assert plan_slot(rec, cl, k(2026, 12, 4, 11, 30))[0] is None


def test_private_chat_lookup():
    import asyncio
    from src.followup.after_delivery import find_chat
    idx = {"viber": {"671234567": [{"id": "v1", "lastMessageCreatedAt": "2026-12-01T10:00:00Z"}]},
           "tg": [{"id": "t1", "userName": "Олена Коваль"}]}

    class SC:
        async def get_chat_messages(self, cid):
            return [{"managerName": "Даша", "createdAt": "2026-12-01T12:00:00Z"}]

    o1 = {"client": {"phone": "+380671234567", "fullname": "Хтось Інший"}, "createdAt": "2026-12-01T09:00:00Z"}
    assert asyncio.run(find_chat(SC(), o1, idx)) == ("v1", "viber:phone")
    o2 = {"client": {"phone": "+380500000000", "fullname": "Коваль Олена"}, "createdAt": "2026-12-01T09:00:00Z"}
    assert asyncio.run(find_chat(SC(), o2, idx)) == ("t1", "telegram:name")
    o3 = {"client": {"phone": "+380500000000", "fullname": "Коваль Олена"}, "createdAt": "2026-11-01T09:00:00Z"}
    assert asyncio.run(find_chat(SC(), o3, idx))[0] is None  # менеджерка не писала в дні замовлення

    # телефон у тексті листування Telegram
    idx2 = {"viber": {}, "tg": [{"id": "t2", "userName": "Ника", "lastMessageCreatedAt": "2026-12-02T10:00:00Z"},
                                {"id": "t3", "userName": "Інна", "lastMessageCreatedAt": "2026-10-02T10:00:00Z"}]}

    class SC2:
        async def get_chat_messages(self, cid):
            return {"t2": [{"text": "Мій номер 093 111 22 33", "createdAt": "2026-12-01T11:00:00Z"}],
                    "t3": [{"text": "0931112233", "createdAt": "2026-10-01T11:00:00Z"}]}[cid]

    o4 = {"client": {"phone": "+380931112233", "fullname": "Вероніка"}, "createdAt": "2026-12-01T12:00:00Z"}
    assert asyncio.run(find_chat(SC2(), o4, idx2)) == ("t2", "telegram:phone-in-chat")
    o5 = {"client": {"phone": "+380931112233", "fullname": "Вероніка"}, "createdAt": "2026-12-20T12:00:00Z"}
    assert asyncio.run(find_chat(SC2(), o5, idx2))[0] is None  # поза вікном дат


def test_repeat_client_new_items():
    from src.followup.after_delivery import new_items
    now = k(2026, 12, 7, 11)
    cur = {"offers": [{"title": "Крем з вітаміном К Usolab", "sku": "U-23-50", "price": 1765, "offerPriceDiscount": 1765},
                      {"title": "Сироватка з пептидами", "sku": "S4-9-30", "price": 900, "offerPriceDiscount": 900}]}
    # перше замовлення — питаємо про все
    it, why = new_items(cur, [], now)
    assert len(it) == 2 and why == "перше замовлення"
    # раніше брала той самий крем у розпив (інший об'єм) — питаємо лише про сироватку
    prev = [{"createdAt": "2026-11-01T10:00:00Z", "offers": [{"title": "О-П Крем з вітаміном К Usolab 15 мл", "sku": "U-23-15"}]}]
    it, why = new_items(cur, prev, now)
    assert [p["sku"] for p in it] == ["S4-9-30"] and "сироватк" in build_text({"offers": it}, "morning")
    # обидва засоби вже знайомі — не пишемо
    prev.append({"createdAt": "2026-11-10T10:00:00Z", "offers": [{"title": "Сироватка з пептидами", "sku": "S4-9-30"}]})
    it, why = new_items(cur, prev, now)
    assert it is None
    # останнє замовлення понад 180 днів тому — питаємо як у нової
    old = [{"createdAt": "2026-03-01T10:00:00Z", "offers": cur["offers"]}]
    it, why = new_items(cur, old, now)
    assert len(it) == 2 and why == "давно не замовляла"
    # без SKU — впізнаємо за назвою без об'єму
    prev2 = [{"createdAt": "2026-11-01T10:00:00Z", "offers": [{"title": "Крем з вітаміном К Usolab 50 мл"}]}]
    cur2 = {"offers": [{"title": "Крем з вітаміном К Usolab", "price": 1, "offerPriceDiscount": 1}]}
    assert new_items(cur2, prev2, now)[0] is None


def test_named_texts():
    # повторна клієнтка — конкретна назва засобу і правильний рід
    t = build_text(o("Крем для регенерації та омолодження шкіри Bio Renaturation Repair Cream Usolab, 20 мл"), "morning", named=True)
    assert "як вам крем Bio Renaturation Repair?" in t and "комфортний" in t
    t = build_text(o("О-П Очищувальна мультикислотна пінка для жирної та комбінованої шкіри, 50 мл"), "morning", named=True)
    assert "пінка" in t and "комфортна" in t
    # два креми в першому замовленні — теж з назвами, а не «як вам засоби?»
    t = build_text(o("Крем для регенерації та омолодження шкіри Bio Renaturation Repair Cream Usolab, 20 мл",
                     "Оновлюючий регенеруючий крем з ретинолом Bio Intensive Regenerate Retinol Cream Usolab, 30 мл"), "morning")
    assert "крем Bio Renaturation Repair і крем Bio Intensive Regenerate" in t


def test_again_text():
    t = build_text(o("Крем для регенерації та омолодження шкіри Bio Renaturation Repair Cream Usolab, 20 мл"), "morning", named=True, again=1)
    assert t == "Доброго дня! 🌸\nЯк вам крем Bio Renaturation Repair? Чи все сподобалось — текстура, відчуття на шкірі? 😊"
    assert "Підкажіть, як вам" in build_text(o("Маска Bio Tone Up Whitening Mask Usolab"), "morning", again=2)
    t4 = build_text(o("Маска Bio Tone Up Whitening Mask Usolab"), "morning", again=3)
    assert "маска Bio Tone Up Whitening? Чи приємна у використанні" in t4 and t4.endswith("💛")
    assert "🌸" in build_text(o("Маска Bio Tone Up Whitening Mask Usolab"), "morning", again=4)  # по колу
    t = build_text(o("Крем A", "Крем B", "Тонер C"), "evening", again=1)
    assert t.startswith("Доброго вечора! 🌸") and "домашній догляд" in t


def test_emoji_sets():
    m = o("Biohydrating Distress Mask Usolab")
    assert build_text(m, "morning", emoji="Б") == ("Доброго дня! 🤍\nСкажіть, будь ласка, як вам маска? Цікавить, чи комфортна "
                                                   "по текстурі і у використанні, чи все підійшло? 🙂")
    assert build_text(m, "morning", emoji="В").startswith("Доброго дня! ☀️") and build_text(m, "morning", emoji="В").endswith("😊")
    assert build_text(m, "evening", emoji="В").startswith("Доброго вечора! 🌙")


def test_manager_asked_pause():
    from src.followup.after_delivery import REPEAT_DAYS, manager_asked
    now, created = k(2026, 12, 21, 11), k(2026, 12, 15, 11)
    ask = lambda t, who="Даша", text="Доброго дня! Як вам крем?": [{"createdAt": t.isoformat(), "managerName": who, "text": text}]
    assert REPEAT_DAYS == 90
    assert manager_asked(ask(k(2026, 12, 18, 11)), created, now) == "менеджерка вже питала «як вам»"
    assert "3 місяців" in manager_asked(ask(k(2026, 10, 1, 11)), created, now)
    assert manager_asked(ask(k(2026, 9, 1, 11)), created, now) is None
    assert manager_asked(ask(k(2026, 12, 18, 11), who=None), created, now) is None
    assert manager_asked(ask(k(2026, 12, 18, 11), text="Бажаєте замовити?"), created, now) is None


def test_recent_sent_pages(monkeypatch):
    import src.followup.after_delivery as ad
    data = [{"order_id": str(i), "chat_id": f"c{i}"} for i in range(1500)]

    class Q:
        def __getattr__(self, n):
            return lambda *a, **kw: self
        def range(self, a, b):
            self.r = (a, b)
            return self
        def execute(self):
            return type("R", (), {"data": data[self.r[0]:self.r[1] + 1]})()
    monkeypatch.setattr(ad, "_db", lambda: Q())
    chats, orders = ad.recent_sent(90)
    assert len(chats) == 1500 and "1400" in orders
