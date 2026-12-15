from src.purchasing.s4d_order import is_order_caption, parse_line, parse_lines, subtract_earlier


def test_caption():
    assert is_order_caption("Smart4derma") and is_order_caption("замовлення Смарт4дерма")
    assert not is_order_caption("") and not is_order_caption("Ваше замовлення") and not is_order_caption(None)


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
