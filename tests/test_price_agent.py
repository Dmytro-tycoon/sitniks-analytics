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


# ---------- «Хочу Догляд!» (10.12) ----------

def _run_dg(msgs, minutes_after, card=None, mode="shadow", uid="u1"):
    import asyncio
    from datetime import datetime, timedelta
    from unittest import mock
    import pytz
    for m in msgs:
        m.setdefault("sentBy", "page" if m.get("managerName") else uid)
    logged = []

    class FakeSC:
        async def get_chat_messages(self, cid): return msgs
    with mock.patch.object(A, "load_cards", return_value={}):
        ag = A.Agent()
    if card:
        ag.cards = {A.ad_key(AD["adInfo"]["adTitle"]): card}
    last = max(m["createdAt"] for m in msgs)
    now = datetime.fromisoformat(last.replace("Z", "+00:00")) + timedelta(minutes=minutes_after)
    chat = {"id": "c1", "userId": uid, "userName": "Тест", "initialSource": "facebook"}
    with mock.patch.object(A, "log_row", side_effect=logged.append), mock.patch.dict(os.environ, {"DG_AGENT_MODE": mode}):
        asyncio.run(ag.handle(FakeSC(), chat, now, "live"))
    return logged, ag


CARD = {"ad_title": AD["adInfo"]["adTitle"], "kind": "combo",
        "items": [{"text": "Крем " + "опис " * 40 + " 10 мл - 375 грн"}, {"img": "u"}]}


def test_dg_states():
    assert A.dg_state(["Хочу Догляд!", "Хочу Догляд!", "+"]) == "dg"
    assert A.dg_state(["Хочу Догляд!", "Доброго дня"]) == "dg"
    assert A.dg_state(["Хочу Догляд!", "Підберіть мені догляд, 41 рік"]) == "other"
    assert A.dg_state(["+"]) == ""
    fb_echo = "Омолоджувальне комбо Facebook" * 2
    assert A.is_ad_echo(fb_echo, AD["adInfo"]["adTitle"]) and not A.is_ad_echo("Хочу Догляд!", AD["adInfo"]["adTitle"])


def test_dg_waits_then_answers_with_variant():
    ad = dict(AD, text="Омолоджувальне комбо FacebookОмолоджувальне комбо Facebook")
    msgs = [ad, M("Хочу Догляд!", "2026-12-01T10:00:02.000Z")]
    logged, _ = _run_dg([dict(x) for x in msgs], 0.2)
    assert logged == []                       # ще чекаємо (може дописати ціну)
    logged, _ = _run_dg([dict(x) for x in msgs], 4, card=CARD)
    r = logged[0]
    assert r["trigger"] == "dg" and r["mode"] == "shadow" and r["sent_ok"] is None
    assert r["variant"] == "question" and r["card_found"]          # картка є, але не надсилаємо (власник 11.12)
    assert r["reply"][-1]["text"] == A.TEXT_DG_Q and not any("img" in s for s in r["reply"])


def test_dg_always_question():
    for card in (None, CARD):
        steps, v = A.dg_reply(A.dg_variant("x"), card)
        assert v == "question" and steps[-1]["text"] == A.TEXT_DG_Q


def test_dg_other_text_or_price_not_dg():
    msgs = [dict(AD), M("Хочу Догляд!", "2026-12-01T10:00:02.000Z"), M("Підберіть догляд, мені 41", "2026-12-01T10:00:30.000Z")]
    logged, ag = _run_dg(msgs, 5)
    assert logged == [] and "c1" in ag.done       # своє повідомлення → менеджерці
    msgs = [dict(AD), M("Хочу Догляд!", "2026-12-01T10:00:02.000Z"), M("Яка ціна?", "2026-12-01T10:00:20.000Z")]
    logged, _ = _run_dg(msgs, 5, card=CARD)
    assert logged and logged[0].get("trigger", "price") == "price"   # ціна → агент «Ціна?»


def test_dg_without_ad_and_manager_first():
    msgs = [M("Хочу Догляд!", "2026-12-01T10:00:02.000Z")]
    logged, _ = _run_dg(msgs, 4)
    assert logged[0]["variant"] == "question_noad"
    msgs = [dict(AD), M("Хочу Догляд!", "2026-12-01T10:00:02.000Z"), M("Вітаю 🤍", "2026-12-01T10:01:00.000Z", mgr="Діана")]
    logged, _ = _run_dg(msgs, 5)
    assert logged == []
    logged, _ = _run_dg([M("Хочу Догляд!", "2026-12-01T10:00:02.000Z")], 4, mode="off")
    assert logged == []


def test_dg_no_split():
    assert {A.dg_variant(f"chat{i}") for i in range(200)} == {"question"}


def test_set_status_retries():
    import asyncio
    from unittest import mock
    from src.price_agent import agent as A

    class R:
        def __init__(self, c): self.status_code = c; self.text = "x"
    calls = []

    async def patch(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("timeout")
        return R(500 if len(calls) == 2 else 200)

    sc = mock.Mock(); sc.base_url = "u"; sc.headers = {}; sc.client.patch = patch
    with mock.patch.object(A.asyncio, "sleep", new=mock.AsyncMock()):
        assert asyncio.run(A.set_status(sc, "c", "s")) is True
    assert len(calls) == 3


def test_dg_greeting_prefix():
    from src.price_agent.agent import dg_state
    assert dg_state(["Добрий ранок, хочу догляд", "Хочу Догляд!"]) == "dg"
    assert dg_state(["Вітаю! Хочу догляд"]) == "dg"
    assert dg_state(["Хочу"]) == "other"
    assert dg_state(["Хочу догляд для жирної шкіри"]) == "other"


def test_uid_isolated_between_tasks():
    """12.12: нічний «наздогін» (окрема задача) не повинен бачити userId чату з основного tick."""
    import asyncio
    from src.price_agent.agent import bind_user, is_mgr

    async def catchup(seen):
        bind_user("client_A")
        await asyncio.sleep(0.02)          # тим часом tick прив'язує інший чат
        seen.append(is_mgr({"sentBy": "client_A", "text": "Хочу Догляд!"}))

    async def tick():
        await asyncio.sleep(0.01)
        bind_user("client_B")

    async def main():
        seen = []
        await asyncio.gather(asyncio.create_task(catchup(seen)), asyncio.create_task(tick()))
        return seen
    assert asyncio.run(main()) == [False]


def test_pick_card_rejects_other_product(monkeypatch):
    """21.12: до реклами сироватки не можна зберегти картку крему, навіть якщо вона найчастіша."""
    import asyncio
    from src.price_agent import agent as ag

    def card(text, at):
        return {"ad_title": "Medik8 Liquid Peptides 16.12", "items": [{"text": text}], "kind": "single", "card_at": at}

    async def fake(title, items):
        return ("Liquid" in items[0]["text"]), items[0]["text"][:10]
    monkeypatch.setattr(ag, "card_matches", fake)
    cream, serum = card("Крем Repair 375 грн", "2026-12-17"), card("Liquid Peptides 5000 грн", "2026-12-16")
    best, rej = asyncio.run(ag.pick_card([(cream, "a"), (cream, "b"), (serum, "c")]))
    assert best[1] == "c" and len(rej) == 1
    best, rej = asyncio.run(ag.pick_card([(cream, "a")]))
    assert best is None and "Medik8" in ag.rejected_text([("Medik8 Liquid Peptides 16.12", rej, False)])

    async def unknown(title, items):
        return None, ""
    monkeypatch.setattr(ag, "card_matches", unknown)      # перевірка недоступна — як раніше, найчастіша
    best, rej = asyncio.run(ag.pick_card([(cream, "a"), (cream, "b"), (serum, "c")]))
    assert best[2] == 2 and not rej


def test_combo_card_needs_both_items(monkeypatch):
    import asyncio
    from src.price_agent import agent as ag

    async def yes(title, items):
        return True, ""
    monkeypatch.setattr(ag, "card_matches", yes)
    pad = " Опис засобу, склад і дія на шкіру, як користуватись і кому підійде найкраще." * 2
    eye = {"text": "Крем для очей" + pad + "\n5 мл - 495 грн"}
    face = {"text": "Крем для обличчя" + pad + "\n10 мл - 375 грн"}
    mk = lambda items: {"ad_title": "🔥Омолоджувальне комбо🔥 20.10", "items": items, "kind": "combo", "card_at": "1"}
    best, rej = asyncio.run(ag.pick_card([(mk([eye]), "a"), (mk([eye]), "b"), (mk([face, eye]), "c")]))
    assert best[1] == "c" and rej[0][0] == "лише один засіб із комбо"


def test_network_is_blocked_in_tests():
    import socket
    import pytest
    with pytest.raises(OSError):
        socket.create_connection(("api.telegram.org", 443), timeout=1)
