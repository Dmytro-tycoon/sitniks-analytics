from datetime import date

from src.purchasing.gifts import CUSHION as C, VITA as V, gifts, order_gifts

SITE = "\nСайт skin-one.com.ua, швидке замовлення з кошика. звʼязок: Viber; подарунок: {}; Реклама: ig. Разом 2 879 грн"


def test_manager_comments():
    for text, want in {
        "❗️Оригінали 🎁кушон": {C},
        "Оригінал + кушон❗️\nЗозуля Т.О.": {C},
        "🎁сироваика": {V},
        "🎁сироваька і кушон": {C, V},
        "Оригінал+Vita❗️": {V},
        "🎁кушон і набір віт С": {C, V},
        "Оригінали❗️🎁 Маска❗️набір віта в подарунок.": {V},
        "❗️зібрано крім крем віт С\n🎁сироватка": {V},
        "❗️зібрано крім Кушон": set(),
        "❗️зібрано крім сироватка 🎁кушон": {C},
        "❗️Сироватка в оригіналі 🎁маска": set(),
        "❗️крем з віт С та сироватка оригінал": set(),
        "Кондратенко Віта Юріївна": set(),
        "": set(),
    }.items():
        assert gifts(text) == want, text
    assert gifts(None) == set()


def test_site_line_used_only_without_manager_gift():
    assert gifts(SITE.format("сироватка Vita Ion Set і кушон Bloomveil")) == {C, V}
    assert gifts("🎁кушон" + SITE.format("сироватка Vita Ion Set")) == {C}
    assert gifts("❗️оригінал" + SITE.format("маска Biodance")) == set()


def test_bought_product_is_not_a_gift():
    assert gifts("❗️оригінал кушон", ["Кушон REJURAN"], ["RJ-15-15"]) == set()
    assert gifts("❗️оригінал кушон 🎁кушон", ["Кушон REJURAN"], ["RJ-15-15"]) == {C}
    assert gifts("Оригінали +кушон🎁 ❗️❗️", ["Кушон REJURAN"], ["RJ-15-15"]) == {C}
    assert gifts("❗️оригінал кушон🎁маска", ["Кушон REJURAN"], ["RJ-15-15"]) == set()
    assert gifts("🎁кушон", ["Тональний кушон Bloomveil"], ["U-40-15"]) == set()  # уже рядком


def test_period():
    o = {"managerComment": "🎁кушон", "products": []}
    assert order_gifts(o, date(2026, 12, 31)) == {C}
    assert order_gifts(o, date(2026, 12, 20)) == order_gifts(o, date(2027, 1, 1)) == order_gifts(o, None) == set()
