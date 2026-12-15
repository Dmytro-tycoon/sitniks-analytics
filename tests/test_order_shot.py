from src.purchasing.order_shot import (GROUP, HUB, KIND, KIND_INV, earlier_items, order_group, parse_hub, parse_line, parse_lines,
                                       subtract_earlier)


def test_caption():
    assert order_group("Smart4derma") == GROUP and order_group("замовлення Смарт4дерма") == GROUP
    assert order_group("Hubislab. Сума 5320") == HUB and order_group("Hubis Lab") == HUB
    assert not order_group("") and not order_group("Ваше замовлення") and not order_group(None)
    assert order_group("Smart4derma і Hubislab") is None


def test_real_order_15_12():
    lines = ["Доброго дня , замовлення на сьогодні:", "504 2шт", "811", "802", "805", "300", "810", "501", "Дякую"]
    assert parse_lines(lines) == ({"504": 2, "811": 1, "802": 1, "805": 1, "300": 1, "810": 1, "501": 1}, [])


def test_quantities():
    for t, want in {"504 дві штуки": 2, "504 - три": 3, "504 (4 шт)": 4, "504 x2": 2, "504 х 3": 3, "504-2 шт.": 2, "504 12шт": 12,
                    "504 п'ять штук": 5, "• 504 2 шт": 2, "1. 504": 1}.items():
        assert parse_line(t) == [("504", want, True, t.strip())], (t, parse_line(t))
    assert parse_line("802-1")[0][:3] == ("802-1", 1, True)
    assert [x[:2] for x in parse_line("811, 504 2шт")] == [("811", 1), ("504", 2)]


def test_unclear_not_guessed():
    for t in ("504 2", "8?1", "504 2шт якщо є", "крем 811", "504 99шт", "504-2"):
        r = parse_line(t)
        assert r and not r[0][2], (t, r)
    for t in ("Дякую", "Доброго дня", ""):
        assert parse_line(t) == []


def test_repeat_same_day():
    a = {"811": 1, "504": 2}
    assert subtract_earlier(a, {}) == a
    assert subtract_earlier(a, dict(a)) == {}
    assert subtract_earlier({"811": 1, "504": 3, "300": 1}, a) == {"504": 1, "300": 1}
    assert subtract_earlier({"403": 1}, a) == {"403": 1}


def test_hub():
    L = lambda a, n, q="": {"article": a, "name": n, "qty": q}
    assert parse_hub([L("HL-23", "Premium Cream 40 г", "2"), L("HL-101", "MineExo 50 мл", "1")], True)[:2] == ({"HL-23": 2, "HL-101": 1}, [])
    assert parse_hub([L("", "крем ботокс 40 мл", "2шт"), L("", "Сироватка ревіталізант 300 мл")])[:2] == ({"HL-23": 2, "HL-105": 1}, [])
    for x in (L("", "крем ботокс"), L("", "крем ботокс 50 мл"), L("", "крем з вітаміном К 40 мл"), L("HL-2?", "крем"), L("HL-23", "крем", "багато"),
              L("", "крем ботокс 40 мл 2шт")):
        g, b, _ = parse_hub([x]); assert not g and len(b) == 1, x
    assert parse_hub([L("HL-23", "Cream 40 г")], True)[1]  # накладна без кількості


def test_note_then_invoice():
    row = lambda kind, d, a, q, g=HUB: ["", g, kind, "", d, a, "", q, "", f"{g}|зс-{d}-7|{a}"]
    j = [row(KIND, "2026-12-15", "HL-23", 1)]
    assert earlier_items(j, HUB, "2026-12-16", KIND_INV) == {"HL-23": 1}
    assert earlier_items(j, HUB, "2026-12-16", KIND) == {}        # нове замовлення наступного дня
    assert earlier_items(j, HUB, "2026-12-25", KIND_INV) == {}
    assert earlier_items([row(KIND, "2026-12-15", "811", 1, GROUP)], GROUP, "2026-12-16", KIND) == {}
    assert subtract_earlier({"HL-23": 1, "HL-51": 1}, {"HL-23": 1}, True) == {"HL-51": 1}
    assert subtract_earlier({"HL-23": 2}, {"HL-23": 1, "HL-51": 1}, True) == {"HL-23": 1}
    assert subtract_earlier({"HL-105": 1}, {"HL-23": 1}, True) == {"HL-105": 1}
