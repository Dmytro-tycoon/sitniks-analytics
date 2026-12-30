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
        if not by_first_message:
            return [dict(c) for c in self.chats if a <= datetime.fromisoformat(c["lastMessageCreatedAt"]) < b]
        self.starts.append(a)
        return [dict(c) for c in self.chats if a <= datetime.fromisoformat(c["createdAt"]) < b]

    async def _get_with_retry(self, url, params=None):
        self.reads = getattr(self, "reads", 0) + 1
        return {"data": self.msgs.get(url.split("/")[-2], [])}

    async def get_chat_messages(self, cid): return self.msgs.get(cid, [])

    async def get_chat(self, cid): return next(c for c in self.chats if c["id"] == cid)

    async def put(self, url, headers=None, json=None):
        self.puts.append((url.split("/")[-1], json["assignedManagerId"]))
        if self.code == 200:
            acc = {16714: D, 16753: V, 22600: DA, 16721: "Єлизавета"}
            (await self.get_chat(url.split("/")[-1]))["assignedManagerName"] = acc[json["assignedManagerId"]]
        return R(self.code)


def chat(i, who, at, src="instagram", last=None):
    return {"userId": "u" + i, "lastMessageCreatedAt": (last or at).isoformat(), "id": i, "assignedManagerName": who, "initialSource": src, "createdAt": at.isoformat()}


@pytest.fixture
def env(monkeypatch):
    e = {"log": {}, "warn": [], "shift": ["Діана", "Віка"]}
    monkeypatch.setattr(sh, "load_shift", lambda d: (e["shift"], e.get("problem")))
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


def msg(at, by="client", cid="", human=None):
    return {"createdAt": at.isoformat(), "sentBy": "u" + cid if by == "client" else "page", "managerName": human}


def old(i, who, gap_h, src="instagram", at=None):
    """Давній чат: попереднє повідомлення gap_h годин тому, клієнтка написала о 06:00."""
    at = at or NOW - timedelta(hours=1)
    return chat(i, who, NOW - timedelta(days=30), src, last=at), [msg(at - timedelta(hours=gap_h), "page", human=who), msg(at, cid=i)]


def run_old(env, items, mode="live", ticks=1):
    sc = SC([c for c, _ in items], {c["id"]: m for c, m in items})
    a = sh.Assigner(mode)
    for k in range(ticks):
        asyncio.run(a.tick(sc, NOW + timedelta(seconds=20 * k)))
    return sc, a


def test_old_client_keeps_her_manager_and_queue_evens_out(env):
    sc, a = run_old(env, [old("o1", V, 100), old("o2", V, 100, at=NOW - timedelta(minutes=50))])
    assert sc.puts == [] and a.counts[("Віка", "Instagram")] == 2         # лишились у Віки, хоч друга — не її черга
    t = NOW + timedelta(minutes=1)
    sc.chats += [chat(f"n{k}", V, t + timedelta(seconds=k)) for k in range(3)]
    asyncio.run(a.tick(sc, t + timedelta(minutes=1)))
    assert [env["log"][(f"n{k}", "live")]["to_manager"] for k in range(3)] == ["Діана", "Діана", "Віка"]


def test_old_client_of_absent_manager_moves_by_turn(env):
    sc, a = run_old(env, [old("o1", DA, 100), old("o2", DA, 100, at=NOW - timedelta(minutes=50)), old("o3", None, 100, at=NOW - timedelta(minutes=40))])
    assert sc.puts == [("o1", 16714), ("o2", 16753), ("o3", 16714)]


def test_continued_talk_not_counted_but_moved_if_absent(env):
    sc, a = run_old(env, [old("o1", V, 5), old("o2", DA, 23, at=NOW - timedelta(minutes=50))])
    assert sc.puts == [("o2", 16714)] and not a.counts
    assert env["log"][("o2", "live")]["counted"] is False


def test_old_only_our_message_waits_for_client(env):
    c, m = old("o1", DA, 100)
    m[-1] = msg(NOW - timedelta(hours=1), "page")                       # наш дотиск, клієнтка мовчить
    sc, a = run_old(env, [(c, m)], ticks=4)
    assert sc.puts == [] and sc.reads == 1                              # повторно не читаємо
    t = NOW + timedelta(minutes=5)
    sc.msgs["o1"].append(msg(t, cid="o1")); sc.chats[0]["lastMessageCreatedAt"] = t.isoformat()
    asyncio.run(a.tick(sc, t + timedelta(seconds=10)))
    assert sc.puts == [("o1", 16714)]


def test_old_answered_today_or_foreign_stays(env):
    c, m = old("o1", DA, 100)
    m.append(msg(NOW - timedelta(minutes=30), "page", human=DA))
    sc, a = run_old(env, [(c, m), old("o2", "Дмитро", 100)])
    assert sc.puts == [] and not a.counts


def test_old_backlog_is_limited_per_tick(env):
    items = [old(f"o{k}", DA, 100) for k in range(12)]
    sc, a = run_old(env, items)
    assert len(sc.puts) == sh.OLD_PER_TICK
    for k in range(1, 4):
        asyncio.run(a.tick(sc, NOW + timedelta(seconds=20 * k)))
    assert len(sc.puts) == 12 and not a.pending


def test_moved_old_chat_stays_with_new_manager_next_day(env):
    sc, a = run_old(env, [old("o1", DA, 100)])
    env["shift"] = ["Даша", "Діана"]
    t = NOW + timedelta(days=1)
    sc.msgs["o1"].append(msg(t - timedelta(minutes=5), cid="o1")); sc.chats[0]["lastMessageCreatedAt"] = (t - timedelta(minutes=5)).isoformat()
    asyncio.run(a.tick(sc, t))
    assert sc.puts == [("o1", 16714)] and sc.chats[0]["assignedManagerName"] == D


def test_report():
    rows = [{"to_manager": "Діана", "channel": "Instagram", "action": "move", "kind": "new", "counted": True},
            {"to_manager": "Віка", "channel": "Facebook", "action": "keep", "kind": "old", "counted": True},
            {"to_manager": "Віка", "channel": "Facebook", "action": "keep", "kind": "old", "counted": False}]
    t = sh.report_text(date(2027, 1, 2), "shadow", ["Діана", "Віка"], rows, [])
    assert "нічого НЕ передано" in t and "Передав би: нових 1, давніх 0" in t and "графіка немає" in t
    assert "Віка: 1 — нових 0, повернулись 1" in t and "поза чергою): 1" in t


# ---------- графік з Google-таблиці ----------

HEAD = [["Графік роботи, січень 2027"], [], ["Дата", "День", "Діана", "Віка", "Даша", "На зміні"]]


def test_schedule_parse():
    from src.assignment import schedule as sc
    d = sc.parse(HEAD + [["1", "", "Діана", "вихідний", " даша ", "дві"], ["2", "", "Віка", "вихідний", "Даша"],
                         ["3", "", "вихідний", "", "вихідний"], ["4", "", "Діана"]], 2027, 1, sh.MANAGER_IDS)
    assert d[1] == ["Діана", "Даша"] and d[4] == ["Діана"]
    assert "02.01" in d[2] and "«Віка»" in d[2] and "нікого" in d[3]
    for rows, y in ((HEAD, 2028), ([["x"]], 2027), ([["Дата", "День", "Оля"]], 2027), ([], 2027)):
        with pytest.raises(ValueError):
            sc.parse(rows, y, 1, sh.MANAGER_IDS)


def test_schedule_sheet_first_copy_as_backup(monkeypatch):
    from src.assignment import schedule as sc
    from datetime import date
    tab, saved, day = {}, {}, date(2027, 1, 1)
    monkeypatch.setattr(sc, "CACHE_SEC", 0)
    monkeypatch.setattr(sc, "_cache", {})
    monkeypatch.setattr(sc, "_fails", {})

    def read(title):
        if isinstance(tab["r"], Exception):
            raise tab["r"]
        return tab["r"]
    monkeypatch.setattr(sc, "read_tab", read)
    get = lambda: sc.shift(day, sh.MANAGER_IDS, lambda: ["Віка"], saved.update)
    tab["r"] = HEAD + [["1", "", "Діана", "вихідний", "Даша"]]
    assert get() == (["Діана", "Даша"], None) and saved == {day: ["Діана", "Даша"]}
    tab["r"] = None                                     # вкладки місяця немає — копія, без попередження
    assert [get() for _ in range(4)] == [(["Віка"], None)] * 4
    tab["r"] = OSError("x")                             # збій: копія, попередження лише з третього разу
    assert [get()[1] is None for _ in range(3)] == [True, True, False]
    tab["r"] = HEAD + [["1", "", "Діана", "вихідний", "Даша"]]
    assert get()[1] is None
    tab["r"] = HEAD + [["1", "", "Діанка", "вихідний", "Даша"]]
    assert "Діанка" in [get() for _ in range(3)][-1][1]
