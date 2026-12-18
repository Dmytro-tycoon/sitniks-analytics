"""Шаблон передоплати з 18.12.2026: посилання одразу, без реквізитів."""
from datetime import datetime, timedelta, timezone

from scripts.morning import receipt_times
from src.followup.price_silent import OTHER_FLOW
from src.followup.silent_mid import PAY_Q, REQS, stop_of

PARTS = ["Зручно оплатити відразу всю суму чи накладним платежем з передоплатою 200 грн? 🙂",
         "Передоплата бронює замовлення, решту сплатите при отриманні на пошті.",
         "Ось посилання, у полі суми вкажіть 200 або повну суму: https://next.privat24.ua/payments/form/%7B%22token%22%7D"]


def test_bots_see_payment_step():
    for t in PARTS + ["\n".join(PARTS)]:
        assert stop_of(t) == "payment" and OTHER_FLOW.search(t)
    assert PAY_Q.search(PARTS[0]) and REQS.search(PARTS[2])


def test_receipt_after_link():
    t0 = datetime(2026, 12, 19, 10, tzinfo=timezone.utc)
    msg = lambda m, **k: {"createdAt": (t0 + timedelta(minutes=m)).isoformat().replace("+00:00", "Z"), **k}
    photo = dict(attachmentUrl="https://x/a.jpg", messageType="image")
    ask = msg(5, managerName="Віка", text=PARTS[2])
    assert receipt_times([msg(0, **photo)], t0 - timedelta(days=1)) == []
    assert len(receipt_times([msg(0, **photo), ask, msg(9, **photo)], t0 - timedelta(days=1))) == 1
