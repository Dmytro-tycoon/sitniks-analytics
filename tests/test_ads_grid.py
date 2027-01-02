"""Сітка «Ефективність реклами 2»: 2027 рік — праворуч від грудня 2026."""
from datetime import date, timedelta

import pytest

from src.sheets.ads_sums import LAST_COL_INDEX, TOTAL_FORMULA_END_COL, col_for_date, col_letter


def test_2026_not_moved():
    assert col_for_date(date(2026, 1, 1)) == 9 and col_letter(col_for_date(date(2026, 12, 31))) == "OA"


def test_2027_right_of_december():
    assert col_for_date(date(2027, 1, 1)) == col_for_date(date(2026, 12, 31)) + 2  # між ними — мітка «Січень 2027»
    assert col_for_date(date(2027, 12, 31)) == LAST_COL_INDEX and col_letter(LAST_COL_INDEX) == TOTAL_FORMULA_END_COL


def test_unique_and_bounds():
    cols = [col_for_date(date(2026, 1, 1) + timedelta(i)) for i in range(730)]
    assert cols == sorted(set(cols)) and min(cols) > 8
    with pytest.raises(ValueError):
        col_for_date(date(2028, 1, 1))
