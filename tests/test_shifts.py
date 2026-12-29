import asyncio
from collections import Counter
from datetime import date, datetime, timedelta

import pytest

from src.assignment import shifts as sh

K = sh.KYIV
D, V, DA = "Діана Кириченко 2", "Вікторія Тумаш 2", "Даша"


def test_hours_and_night():
    at = lambda h, m=0: K.localize(datetime(2027, 1, 2, h, m))
    assert not sh.working(at(6, 59)) and sh.working(at(7)) and sh.working(at(22, 59)) and not sh.working(at(23))
    assert sh.night_start(at(7)) == K.localize(datetime(2027, 1, 1, 23, 0))


def test_decide_turns():
    on = ["Діана", "Віка"]
    assert sh.decide(V, on, Counter(), "Instagram") == ("keep", "Віка")                 # рівно — лишаємо
    c = Counter({("Віка", "Instagram"): 1})
    assert sh.decide(V, on, c, "Instagram") == ("move", "Діана")                        # на зміні, але не її черга
    assert sh.decide(D, on, c, "Instagram") == ("keep", "Діана")
    assert sh.decide(DA, on, c, "Instagram") == ("move", "Діана")                       # не на зміні
    assert sh.decide(None, on, c, "Instagram") == ("move", "Діана")                     # нічий
    assert sh.decide(V, on, c, "Facebook") == ("move", "Діана")                         # у каналі рівно — менше разом
    assert sh.decide("Дмитро", on, c, "Instagram") == ("foreign", None)
    assert sh.decide(V, ["Даша"], Counter({("Даша", "Instagram"): 9}), "Instagram") == ("move", "Даша")


def test_split_is_equal_whatever_sitniks_does():
    c, on = Counter(), ["Віка", "Даша"]
    for i in range(41):
        _, who = sh.decide([V, V, D][i % 3], on, c, "Instagram")
        c[(who, "Instagram")] += 1
    assert sorted(c.values()) == [20, 21]


class R:
    def __init__(self, code=200): self.status_code, self.text = code, "x"


class SC:
    base_url, headers = "u", {}

    def __init__(self, chats, msgs=None, code=200):
        self.chats, self.msgs, self.code, self.puts, self.starts, self.client = chats, msgs or {}, code, [], [], self

    async def get_all_chats(self, a, b, by_first_message=False):
        assert by_first_message
        self.starts.append(a)
        return [dict(c) for c in self.chats if a <= datetime.fromisoformat(c["createdAt"]) < b]

    async def get_chat_messages(self, cid): return self.msgs.get(cid, [])

    async def get_chat(self, cid): return next(c for c in self.chats if c["id"] == cid)

    async def put(self, url, headers=None, json=None):
        self.puts.append((url.split("/")[-1], json["assignedManagerId"]))
        if self.code == 200:
            acc = {16714: D, 16753: V, 22600: DA, 16721: "Єлизавета"}
            (await self.get_chat(url.split("/")[-1]))["assignedManagerName"] = acc[json["assignedManagerId"]]
        return R(self.code)


def chat(i, who, at, src="instagram"):
    return {"id": i, "assignedManagerName": who, "initialSource": src, "createdAt": at.isoformat()}


@pytest.fixture
def env(monkeypatch):
    e = {"log": {}, "warn": [], "shift": ["Діана", "Віка"]}
    monkeypatch.setattr(sh, "load_shift", lambda d: e["shift"])
    monkeypatch.setattr(sh, "log_row", lambda r: e["log"].__setitem__((r["chat_id"], r["mode"]), r))
    monkeypatch.setattr(sh, "load_log", lambda d, m: [r for r in e["log"].values()
                                                      if r["mode"] == m and r["day"] == d.isoformat()])
    from src.price_agent import agent

    async def note(t): e["warn"].append(t)
    monkeypatch.setattr(agent, "notify_text", note)
    return e


NOW = K.localize(datetime(2027, 1, 2, 7, 0))


def test_morning_takes_night_chats_only_incoming_channels(env):
    n = NOW - timedelta(hours=3)
    sc = SC([chat("old", DA, NOW - timedelta(hours=9)), chat("a", DA, n), chat("b", DA, n + timedelta(minutes=1)),
             chat("tg", DA, n + timedelta(minutes=2), "telegram_bot"),
             chat("vb", DA, n, "viber_private"), chat("tp", DA, n, "telegram_private")])
    a = sh.Assigner("live")
    asyncio.run(a.tick(sc, NOW))
    assert sc.puts == [("a", 16714), ("b", 16753), ("tg", 16714)]
    asyncio.run(a.tick(sc, NOW + timedelta(seconds=20)))
    assert len(sc.puts) == 3 and sc.starts[1] > sc.starts[0]          # далі — лише коротке вікно


def test_shadow_never_writes_to_sitniks(env):
    sc = SC([chat("a", DA, NOW - timedelta(hours=1))])
    asyncio.run(sh.Assigner("shadow").tick(sc, NOW))
    assert sc.puts == [] and env["log"][("a", "shadow")]["to_manager"] == "Діана"


def test_answered_stays_but_counts_in_queue(env):
    t = NOW - timedelta(hours=1)
    sc = SC([chat("x", D, t), chat("a", D, t + timedelta(minutes=1)), chat("b", V, t + timedelta(minutes=2)),
             chat("c", D, t + timedelta(minutes=3))], {"a": [{"managerName": D}]})
    asyncio.run(sh.Assigner("live").tick(sc, NOW))
    assert env["log"][("a", "live")]["action"] == "answered"
    assert env["log"][("b", "live")]["to_manager"] == env["log"][("c", "live")]["to_manager"] == "Віка"
    assert sc.puts == [("c", 16753)]


def test_restart_keeps_counts_and_manual_handover(env):
    sc = SC([chat("a", D, NOW - timedelta(hours=1))])
    asyncio.run(sh.Assigner("live").tick(sc, NOW))
    sc.chats[0]["assignedManagerName"] = DA                            # людина передала вручну
    b = sh.Assigner("live")
    asyncio.run(b.tick(sc, NOW + timedelta(minutes=5)))
    assert sc.puts == [] and b.counts[("Діана", "Instagram")] == 1


def test_failure_retries_then_warns_once(env):
    sc = SC([chat("a", DA, NOW - timedelta(hours=1))], code=400)
    a = sh.Assigner("live")
    for i in range(5):
        asyncio.run(a.tick(sc, NOW + timedelta(seconds=20 * i)))
    assert len(sc.puts) == 3 and len(env["warn"]) == 1 and not env["log"]


def test_no_schedule_warns_and_does_nothing(env):
    env["shift"] = []
    sc = SC([chat("a", DA, NOW)])
    a = sh.Assigner("live")
    asyncio.run(a.tick(sc, NOW)); asyncio.run(a.tick(sc, NOW))
    assert sc.puts == [] and len(env["warn"]) == 1


def test_report():
    rows = [{"to_manager": "Діана", "channel": "Instagram", "action": "move"},
            {"to_manager": "Віка", "channel": "Facebook", "action": "keep"}]
    t = sh.report_text(date(2027, 1, 2), "shadow", ["Діана", "Віка"], rows, [])
    assert "нічого НЕ передано" in t and "Передав би: 1 · без змін: 1" in t and "графіка немає" in t
