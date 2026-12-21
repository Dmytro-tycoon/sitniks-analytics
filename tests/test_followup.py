from datetime import datetime, timedelta, timezone

from src.followup.price_silent import classify, group_of, render, report_text

T0 = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)  # 11:00 Київ


def msg(minutes, text, manager=False, attach=False):
    m = {"createdAt": (T0 + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z"),
         "text": text, "messageScope": "standard", "attachments": ["x"] if attach else []}
    if manager:
        m["managerName"] = "Даша"
    return m


PRICE_CHAT = [
    msg(0, "Яка ціна?"),
    msg(2, "Вітаю 🤍", True),
    msg(3, "Крем з вітаміном К… 15 мл - 725 грн", True),
    msg(3, "", True, attach=True),
    msg(4, "Бажаєте спробувати?)", True),
]


def at(hours):
    return T0 + timedelta(hours=hours)


def test_candidate_in_window():
    v = classify(PRICE_CHAT, False, at(5))
    assert v.ok, v.reason


def test_too_early_and_too_late():
    assert classify(PRICE_CHAT, False, at(2)).reason == "ще рано (<3 год тиші)"
    assert classify(PRICE_CHAT, False, at(23)).reason == "вікно 22 год минуло"


def test_exclusions():
    assert classify(PRICE_CHAT, True, at(5)).reason == "має замовлення"
    assert not classify(PRICE_CHAT + [msg(10, "Ні, дякую")], False, at(5)).ok  # last from client
    refused = PRICE_CHAT[:1] + [msg(1, "Ні, дякую")] + PRICE_CHAT[1:]
    assert classify(refused, False, at(5)).reason == "відмова / «подумаю»"
    agreed = PRICE_CHAT + [msg(6, "Так, бажаю"), msg(7, "Як зручно оплатити?", True)]
    assert not classify(agreed, False, at(5)).ok
    flow = PRICE_CHAT + [msg(6, "Для вас сьогодні знижка 10% 😊", True)]
    assert classify(flow, False, at(5)).reason == "інший дотиск (−10% / реквізити)"
    no_price_q = [msg(0, "Хочу Догляд!")] + PRICE_CHAT[1:]
    assert classify(no_price_q, False, at(5)).reason == "не питала ціну"


def test_pdrn_percent_is_not_discount_flow():
    chat = PRICE_CHAT + [msg(5, "У складі: Полінуклеотиди (PDRN) 10% - колаген", True)]
    assert classify(chat, False, at(5)).ok


def test_texts_and_groups():
    assert render("кремом з вітаміном К", at(0), at(5)) == (
        "Добрий день! 🌿 Сьогодні ви цікавились кремом з вітаміном К. Хочете, підкажу, чи підійде цей засіб саме вам?")
    assert render(None, at(0), at(24)).startswith("Добрий день! 🌿 Вчора ви цікавились нашим доглядом.")
    assert group_of("abc") == group_of("abc") and group_of("abc") in ("A", "B")
    ids = [f"chat{i}" for i in range(400)]
    share = sum(group_of(i) == "A" for i in ids) / len(ids)
    assert 0.4 < share < 0.6


def test_report_text_shadow():
    stats = {"mode": "shadow", "checked": 3, "A": [{"client_name": "Іра", "manager": "Даша", "message": "Текст", "sent_ok": None}],
             "B": [{"client_name": "Оля"}], "errors": []}
    t = report_text(stats, at(2))
    assert "тіньовий режим" in t and "надіслав би" in t and "Оля" in t


def _compose(texts, monkeypatch, names):
    import asyncio
    from datetime import timedelta
    from src.followup import price_silent as ps, silent_mid as sm
    import pytz
    from datetime import datetime
    now = datetime(2026, 12, 22, 9, 0, tzinfo=pytz.utc)

    async def fake(t, *a):
        return next((v for k, v in names.items() if k in " ".join(t)), None)
    monkeypatch.setattr(ps, "extract_product", fake)
    monkeypatch.setattr(sm, "extract_product", fake)
    return asyncio.run(ps.compose(texts, now - timedelta(hours=20), now))


PAD = " Опис засобу, склад і дія на шкіру, як користуватись і кому підійде найкраще." * 2


def test_offer_texts(monkeypatch):
    face = "Омолоджувальний крем Repair" + PAD + "\n10 мл - 375 грн\n20 мл - 685 грн"
    eye = "Крем для очей Eye Cream" + PAD + "\n30 мл - 2165 грн\n5 мл - 495 грн"
    k50 = "Крем з вітаміном К" + PAD + "\n50 мл - 1895 грн."
    n = {"Repair": "крем Repair", "Eye": "крем для очей", "вітаміном": "крем К"}
    _, t, v = _compose([face], monkeypatch, n)
    assert v == "small" and "10 мл за 375 грн" in t and t.startswith("Добрий день! 🌿 Вчора")
    _, t, v = _compose([face, "10 мл немає"], monkeypatch, n)
    assert "20 мл за 685 грн" in t
    _, t, v = _compose([k50], monkeypatch, n)
    assert v == "single" and "50 мл за 1895 грн" in t
    _, t, v = _compose([face, eye, face], monkeypatch, n)   # та сама картка двічі — не третій засіб
    assert v == "two_small" and "разом 870 грн" in t
    _, t, v = _compose([face, k50], monkeypatch, n)          # два креми для обличчя — вибір, без суми
    assert v == "alt" and "разом" not in t
    _, t, v = _compose(["Фото каталогу"], monkeypatch, {})
    assert v == "none" and "нашим доглядом" in t
    _, t, v = _compose(["Набір з 4 засобів" + PAD, "Ціна 4745 грн"], monkeypatch, {})
    assert v == "kit" and "набором за 4745 грн" in t
    _, t, v = _compose([face + "\n\n" + eye + "\n\nЯкі об'єми бажаєте?)"], monkeypatch, n)   # два засоби одним повідомленням
    assert v == "two_small" and "разом 870 грн" in t
    _, t, v = _compose(["30 мл - 3750 грн", "Бажаєте спробувати?)"], monkeypatch, {})
    assert v == "single" and "засобом – 30 мл за 3750 грн" in t
    serum = "Сироватка Peptide" + PAD + "\n30 мл - 1490 грн"
    _, t, v = _compose([serum, eye], monkeypatch, {**n, "Peptide": "сироватку Peptide"})   # радимо один — менший об'єм
    assert v == "two" and "крем для очей 5 мл за 495 грн" in t and "1490" not in t
    kc = "Крем з вітаміном К USOLAB" + PAD + "\n15 мл - 725 грн\n50 мл.- 1765 грн."
    _, t, v = _compose([kc], monkeypatch, n)      # 15 мл закінчується → розпив 10 мл
    assert v == "small" and "розпив 10 мл за 353 грн" in t and "725" not in t
    _, t, v = _compose([kc, "10 мл немає"], monkeypatch, n)
    assert "725" not in t and "353" not in t
    _, t, v = _compose(["15 мл - 725 грн", "Бажаєте?"], monkeypatch, {})
    assert "кремом з вітаміном К" in t and "розпив 10 мл за 353 грн" in t
    _, t, v = _compose([face, "Liquid Peptides Medik8 30 мл - 5000 грн", "Бажаєте?"], monkeypatch,
                       {**n, "Liquid": "сироваткою Liquid Peptides"})      # агент дав не ту картку, менеджерка уточнила
    assert "сироваткою Liquid Peptides – 30 мл за 5000 грн" in t
    _, t, v = _compose(["Набір" + PAD + "\nВартість: 4745 грн", "Наборів вже немає в наявності , але можна придбати окремо засоби з набору, надіслати вам?"], monkeypatch, {})
    assert v == "none" and "4745" not in t
    _, t, v = _compose([k50, "50 мл.-1865 грн."], monkeypatch, n)       # та сама позиція зі знижкою
    assert "кремом К" in t or "крем К" in t
    assert "1865" in t
    _, t, v = _compose([face, eye, "Крем 50 мл. Крем під очі 30 мл. 4010 грн."], monkeypatch, n)
    assert v == "two_small"


def test_agent_price_chat():
    """Ціну надіслав агент «Ціна?» — повідомлення без managerName, відрізняємо за sentBy."""
    def m(mi, text, who):
        return {**msg(mi, text), "sentBy": who}
    chat = [m(0, "Яка ціна?", "c"), m(1, "Крем… 15 мл - 765 грн", "shop"), m(1, "Бажаєте спробувати? 🙂", "shop")]
    assert classify(chat, False, at(5)).reason == "менеджерка не відповідала"
    assert classify(chat, False, at(5), "c").ok
    assert not classify(chat + [m(9, "Хочу спробувати", "c")], False, at(5), "c").ok
    bye = chat + [m(9, "Дякую", "c"), m(10, "Звертайтеся за потреби 😊", "shop")]
    assert not classify(bye, False, at(5), "c").ok
    assert not classify(chat + [m(9, "Поки дякую", "c"), m(10, "Добре", "shop")], False, at(5), "c").ok
    no = chat + [m(9, "А ні, я шукаю саме бб", "c"), m(9, "Дякую гарно)", "c"), m(10, "🙂", "shop")]
    assert not classify(no, False, at(5), "c").ok
    assert not classify(chat + [m(9, "Дякую гарно)", "c"), m(10, "🙂", "shop")], False, at(5), "c").ok
    assert classify(chat + [m(9, "Дякую", "c"), m(10, "Бажаєте спробувати?", "shop")], False, at(5), "c").ok


def test_two_spf_is_choice():
    from src.followup.price_silent import _same_use
    assert _same_use("санблок SPF 30", "крем-гель SPF 50")
    assert not _same_use("крем Repair", "крем для очей Repair")


def test_long_product_name_is_kept(monkeypatch):
    import asyncio
    from src.followup import silent_mid as sm
    name = "омолоджуючий крем для очей Bio Renaturation Repair Eye Cream Intensive"
    assert 60 < len(name) <= 90

    async def fake(system, text):
        return {"product": name}
    monkeypatch.setattr(sm, "_ask_json", fake)
    assert asyncio.run(sm.extract_product(["картка"], "acc")) == name
