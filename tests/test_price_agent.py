"""Швидкі перевірки агента «Ціна?» (без мережі). Запуск: venv/bin/python tests/test_price_agent.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.price_agent import agent as A

AD = {"createdAt": "2026-12-01T10:00:00.000Z", "text": "Омолоджувальне комбо Facebook", "adInfo": {"adTitle": "Омолоджувальне комбо Facebook"}}
def M(t, at, mgr=None, url=""):
    d = {"createdAt": at, "text": t, "attachmentUrl": url}
    if mgr: d["managerName"] = mgr
    return d

def test_price_detect_after_ad():
    msgs = [AD, M("Доброго дня. Ціна набору?", "2026-12-01T10:00:05.000Z")]
    qs = A.client_questions(msgs, A.ad_message(msgs))
    assert qs == ["Доброго дня. Ціна набору?"] and A.PRICE_Q.search(qs[0])
    assert not A.PRICE_Q.search("Хочу Догляд!")

def test_extract_card_skips_greeting_and_question():
    card_txt = "🧴 КРЕМ ДЛЯ ОБЛИЧЧЯ\n" + "опис " * 40 + "\n10 мл - 375 грн\n50 мл - 1845 грн"
    eye = "Крем для очей\n" + "опис " * 40 + "\n5 мл - 495 грн"
    msgs = [AD, M("ціна?", "2026-12-01T10:00:05.000Z"),
            M("Вітаю 🤍", "2026-12-01T10:01:00.000Z", "Віка"),
            M(card_txt, "2026-12-01T10:01:01.000Z", "Віка"),
            M("", "2026-12-01T10:01:02.000Z", "Віка", url="https://cdn/x.jpg"),
            M(eye, "2026-12-01T10:01:03.000Z", "Віка"),
            M("Бажаєте?🙂", "2026-12-01T10:01:04.000Z", "Віка")]
    c = A.extract_card(msgs)
    assert c and c["kind"] == "combo" and len(c["items"]) == 3
    r = A.build_reply(c)
    assert r[0] == {"text": A.GREETING} and r[-1] == {"text": A.Q_COMBO}

def test_no_card_without_price():
    msgs = [AD, M("ціна?", "2026-12-01T10:00:05.000Z"),
            M("Зможете відповісти на декілька уточнюючих питань щодо шкіри?", "2026-12-01T10:01:00.000Z", "Віка")]
    assert A.extract_card(msgs) is None

if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)


def test_set_question():
    from src.price_agent.agent import question_for, Q_SET, Q_SINGLE
    assert question_for("single", "USOLAB K-SET з вітаміном K") == Q_SET
    assert question_for("single", "💚 USOLAB K Cream") == Q_SINGLE


def test_morning_catchup_window():
    import asyncio
    from datetime import datetime
    from unittest import mock
    import pytz
    from src.price_agent import agent as A

    class FakeSC:
        base_url = "x"
        def __init__(self): self.calls = []
        async def _get_with_retry(self, url, params=None):
            self.calls.append(params); return {"data": []}

    ky = pytz.timezone("Europe/Kiev")
    with mock.patch.object(A, "load_cards", return_value={}):
        ag = A.Agent()
    for hm, expect_start in [((7, 30), "2026-12-03 22:40"), ((10, 0), "2026-12-04 09:40")]:
        sc = FakeSC()
        fixed = ky.localize(datetime(2026, 12, 4, *hm)).astimezone(pytz.utc)
        with mock.patch.object(A, "datetime", wraps=datetime) as dt:
            dt.now.return_value = fixed
            asyncio.run(ag.tick(sc, "live"))
        start = datetime.fromisoformat(sc.calls[0]["firstMessageStartDate"]).astimezone(ky)
        assert start.strftime("%Y-%m-%d %H:%M") == expect_start, start
    assert ag.catchup_day.isoformat() == "2026-12-04"
