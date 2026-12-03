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
