from datetime import datetime

from src.purchasing.originals import day_totals, new_lines, parse_entry

RED = {"effectiveFormat": {"backgroundColor": {"red": 1}}}
WHITE = {"effectiveFormat": {"backgroundColor": {"red": 1, "green": 1, "blue": 1}}}


def test_parse_entry():
    for t, e in {"524": ("524", 1), "524(2)": ("524", 2), "400 -2 шт.": ("400", 2), "734(3 шт)": ("734", 3),
                 "708-3шт": ("708", 3), "408-1": ("408-1", 1), "802-1(2)": ("802-1", 2), "708-1 шт": ("708", 1), "734 як подарунок": ("734", 1)}.items():
        assert parse_entry(t) == e
    for t in ("крем 300 мл", "300 мл крем", "5241", "100", "ag skin спф 50", ""):
        assert parse_entry(t) is None


def test_totals_red_only_and_delta():
    c = lambda t, f: {"formattedValue": t, **f}
    grid = [[{}, {}], [c("15.12", WHITE), {}], [{}, c("400", RED)], [{}, c("400(2)", RED)], [{}, c("734", WHITE)]]
    t = day_totals(grid, 12, datetime(2026, 12, 16))
    assert dict(t) == {("2026-12-15", "400"): 3}
    first = new_lines(t, [], "2026-12-16")
    assert [x[2] for x in first] == [3]
    assert new_lines(t, [first[0][3]], "2026-12-16") == []
    t[("2026-12-15", "400")] = 4  # дописали пізніше → лише різниця, з новим ключем
    more = new_lines(t, [first[0][3]], "2026-12-16")
    assert more[0][2] == 1 and more[0][3] != first[0][3]
    assert new_lines({("2026-12-14", "400"): 1}, [], "2026-12-16") == []  # до START


def test_pro_code_key_roundtrip():
    a = new_lines({("2026-12-15", "802-1"): 2, ("2026-12-15", "802"): 1}, [], "2026-12-16")
    assert len(a) == 2 and new_lines({("2026-12-15", "802-1"): 2, ("2026-12-15", "802"): 1}, [x[3] for x in a], "2026-12-16") == []


def test_year_for_previous_december():
    grid = [[{}, {}], [{"formattedValue": "31.12"}, {}], [{}, {"formattedValue": "400", **RED}]]
    assert list(day_totals(grid, 12, datetime(2027, 1, 1))) == [("2026-12-31", "400")]
