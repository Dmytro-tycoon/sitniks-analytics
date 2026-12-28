"""Цифри дашборда власника: РНП (Google Sheets) + satisfaction_daily (Supabase) + параметри dashboard_config.

Лише читання. День D — останній, за який у РНП уже є і оборот, і реклама (тобто ранковий звіт зроблено).
Місяць порівнюємо з тими самими числами попереднього місяця. Погоджено з власником 18.12.2026 (порядок Б → А → В).
"""
from __future__ import annotations

import calendar
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import pytz

KYIV = pytz.timezone("Europe/Kiev")
LOCAL = Path(__file__).resolve().parents[2] / "config" / "dashboard.local.json"  # не в git
ROWS = {"to": 40, "m": 42, "lead": 45, "n": 46, "rep": 47, "ad": 55}
CH = ("ig", "fb", "site_fb", "site_g", "site")  # п'ять колонок каналів ліворуч від колонки дня
MIN_DAYS = 5  # раніше прогноз місяця надто хиткий


def load_config() -> dict:
    """Прибуток, борг і структура витрат — приватні: лише Supabase dashboard_config (або локальний файл), НЕ в репозиторії."""
    if LOCAL.exists():
        return json.loads(LOCAL.read_text(encoding="utf-8"))
    from src.database.supabase_client import get_client
    return get_client().table("dashboard_config").select("data").eq("id", 1).single().execute().data["data"]


# ---------- чисті функції ----------

def parse_month(values: list, year: int, month: int, today: date) -> dict:
    """Вкладка «РНП День» → {дата: {"all": {...}, "ig": {...}, ...}}. Вкладка минулого року → {}."""
    if len(values) < max(ROWS.values()):
        return {}

    def num(r, c):
        x = values[r - 1][c] if c < len(values[r - 1]) else 0
        return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0

    cols = {}
    for c, x in enumerate(values[37]):
        if isinstance(x, (int, float)) and float(x).is_integer() and 1 <= x <= calendar.monthrange(year, month)[1]:
            cols.setdefault(int(x), c)
    out = {}
    for d, c in cols.items():
        if c < 5 or not num(ROWS["to"], c):
            continue
        day = date(year, month, d)
        if day > today:  # заповнено «майбутнє» — це торішня вкладка з тією самою назвою
            return {}
        out[day] = {"all": {k: num(r, c) for k, r in ROWS.items()},
                    **{ch: {k: num(r, c - 5 + i) for k, r in ROWS.items()} for i, ch in enumerate(CH)}}
    return out


def total(days: dict, a: date, b: date, *chs) -> dict:
    res = {k: 0.0 for k in ROWS}
    n = 0
    for d, v in days.items():
        if a <= d <= b:
            n += 1
            for ch in chs or ("all",):
                for k in ROWS:
                    res[k] += v[ch][k]
    return {**res, "days": n}


def ratio(a, b) -> Optional[float]:
    return a / b if b else None


def forecast(mtd: dict, month_days: int, model: dict) -> Optional[float]:
    """Чистий прибуток місяця за поточним темпом."""
    if mtd["days"] < MIN_DAYS:
        return None
    k = month_days / mtd["days"]
    return (mtd["m"] - mtd["ad"] - model["variable"] * mtd["to"]) * k + model["gift_back"] - model["fixed"]


def for_debt(last7: dict, dm: dict) -> float:
    """Скільки можна закинути на борг сьогодні: середнє вільних грошей за 7 днів, не більше ліміту."""
    if not last7["days"]:
        return 0.0
    free = (last7["m"] - last7["ad"] - dm["variable"] * last7["to"]) / last7["days"] - (dm["fixed"] + dm["family"]) / 30
    return max(0.0, min(free, dm["cap"] / 30))


def window(rows: list, metric: str, days: int, shift: int = 0) -> Optional[dict]:
    """Частка за останні `days` порахованих днів показника; shift=1 — попереднє таке саме вікно."""
    r = {x["day"]: x for x in rows if x["metric"] == metric}
    if not r:
        return None
    end = date.fromisoformat(max(r)) - timedelta(days=days * shift)
    start = end - timedelta(days=days - 1)
    part = [x for d, x in r.items() if start.isoformat() <= d <= end.isoformat()]
    den = sum(float(x["den"]) for x in part)
    return {"v": sum(float(x["num"]) for x in part) / den, "den": den, "num": sum(float(x["num"]) for x in part),
            "a": start, "b": end, "days": len(part)} if den else None


def grade(v, good, edge, higher=True) -> str:
    """ok — ціль виконано; warn — між мінімумом і ціллю; bad — гірше мінімуму; wait — немає даних."""
    if v is None:
        return "wait"
    if not higher:
        v, good, edge = -v, -good, -edge
    return "ok" if v >= good else "warn" if v >= edge else "bad"


def build(days: dict, sat: list, cfg: dict, today: date, products: Optional[list] = None,
          cohorts: Optional[list] = None, ads_month: Optional[dict] = None, regulars: Optional[dict] = None) -> dict:
    ready = [d for d, v in days.items() if d < today and v["all"]["to"] > 0 and v["all"]["ad"] > 0]
    if not ready:
        raise RuntimeError("у РНП немає жодного повного дня")
    D = max(ready)
    first = D.replace(day=1)
    prev_end = first - timedelta(days=1)
    pa, pb = prev_end.replace(day=1), prev_end.replace(day=min(D.day, prev_end.day))
    now, was = total(days, first, D), total(days, pa, pb)
    md = calendar.monthrange(D.year, D.month)[1]
    pay = {}
    for k, chs in {"all": (), "ig": ("ig",), "fb": ("fb",), "site": ("site_fb", "site_g", "site")}.items():
        n_, w_ = total(days, first, D, *chs), total(days, pa, pb, *chs)
        pay[k] = {"v": ratio(n_["m"], n_["ad"]), "was": ratio(w_["m"], w_["ad"]), "m": n_["m"], "ad": n_["ad"]}
    s = {}
    for m, w in (("repeat90", 30), ("reply15", 14), ("ttn_next_day", 14), ("conv_ig", 14), ("conv_fb", 14), ("refusal", 30)):
        s[m] = {"now": window(sat, m, w), "was": window(sat, m, w, 1)}
    for k, shift in (("now", 0), ("was", 1)):
        w = window(sat, "direct_new", 14, shift)
        s.setdefault("direct_new", {})[k] = {**w, "v": w["num"] / w["days"]} if w else None
    net_prev = cfg["net"].get(f"{prev_end:%Y-%m}")
    return {"D": D, "first": first, "pa": pa, "pb": pb, "month_days": md, "now": now, "was": was, "day": days[D]["all"],
            "chart": [(d, days[d]["all"]) for d in sorted(days) if first <= d <= D],
            "pay": pay, "sat": s, "goal": cfg["goal"], "net_prev": net_prev, "prev_end": prev_end,
            "forecast": forecast(now, md, cfg["model"]), "debt": cfg["debt"],
            "for_debt": for_debt(total(days, D - timedelta(days=6), D), cfg["debt_model"]),
            "late": (today - D).days > 1, "budget": budget(days, D), "loco": locomotives(products or []), "growth": cfg.get("growth") or {},
            "repeat": repeat_orders(days, D), "client": new_client(cohorts or [], ads_month or {}), "channels": by_channel(cohorts or [], days), "first_products": first_products(cohorts or []), "regulars": regulars}


def actions(x: dict) -> list:
    """До трьох справ на сьогодні: найбільші відхилення від цілей, за часткою недобору. [(вага, що, чому, масштаб)]"""
    from src.dashboard.page import dec, pct, money
    out = []
    p = x["pay"]["site"]
    if p["v"] is not None and p["v"] < 1.5:
        out.append((2 * (1 - p["v"] / 1.5), "Розібрати рекламу сайту по оголошеннях",
                    f"З початку місяця витратили {money(p['ad'])}, маржа з сайту {money(p['m'])}. Окупність {dec(p['v'])} при мінімумі 1,5.",
                    f"До мінімуму бракує {money(1.5 * p['ad'] - p['m'])} маржі"))
    for k, name in (("ig", "Instagram"), ("fb", "Facebook")):
        p = x["pay"][k]
        if p["v"] is not None and p["v"] < 2.5:
            out.append((2 * (1 - p["v"] / 2.5), f"Вимкнути слабкі оголошення в {name}",
                        f"Окупність {dec(p['v'])} при мінімумі 2,5. Витрати з початку місяця {money(p['ad'])}.",
                        f"До мінімуму бракує {money(2.5 * p['ad'] - p['m'])} маржі"))
    s = x["sat"]

    def low(m, goal, what, why):
        n, w = s[m]["now"], s[m]["was"]
        if n and n["v"] < goal:
            out.append((1 - n["v"] / goal, what, why.format(v=pct(n["v"]), g=pct(goal)),
                        f"Двома тижнями раніше {pct(w['v'])}" if w else ""))
    low("ttn_next_day", .70, "Перевірити, чому посилки їдуть пізніше", "ТТН до наступного дня отримали {v} замовлень. Ціль {g}.")
    low("reply15", .95, "Прискорити відповіді в чатах", "До 15 хвилин відповіли в {v} чатів. Ціль {g}.")
    low("conv_ig", .13, "Переглянути нові чати Instagram без замовлення", "Замовили {v} нових чатів. Ціль {g}.")
    low("conv_fb", .055, "Переглянути нові чати Facebook без замовлення", "Замовили {v} нових чатів. Ціль {g}.")
    n, w = s["direct_new"]["now"], s["direct_new"]["was"]
    if n and w and n["v"] < .85 * w["v"]:
        out.append((1 - n["v"] / w["v"], "Перевірити, чи виходять нові сторіс",
                    f"Нових замовлень без реклами {dec(n['v'], 1)} на день, двома тижнями раніше було {dec(w['v'], 1)}.", "Нові клієнтки без витрат на рекламу"))
    n = s["refusal"]["now"]
    if n and n["v"] > .015:
        out.append((n["v"] / .015 - 1, "Розібрати відмови на пошті", f"Не забрали {pct(n['v'])} посилок. Межа 1,5%.", ""))
    a, b = ratio(x["now"]["m"], x["now"]["to"]), ratio(x["was"]["m"], x["was"]["to"])
    if a and b and b - a > .02:
        out.append(((b - a) / b, "Перевірити, які товари знизили маржу", f"Маржа {pct(a)} від обороту, місяць тому {pct(b)}.",
                    f"Різниця {money((b - a) * x['now']['to'])} з початку місяця"))
    return sorted(out, key=lambda z: -z[0])[:3]


# ---------- важелі росту: бюджет і локомотиви (власник 18.12.2026) ----------

LOCO_AVG, LOCO_MIN, LOCO_BIG, LOCO_WEEKS = 7, 3.5, 40, 8  # замовлень на тиждень; провал = менше половини порога


def budget(days: dict, D: date) -> list:
    """Фактичні витрати по каналах: день D, середнє за 7 днів, тиждень перед тим, окупність 7 днів і порада."""
    a, b = D - timedelta(days=6), D - timedelta(days=7)
    out = []
    for key, chs in (("all", ()), ("ig", ("ig",)), ("fb", ("fb",)), ("site", ("site_fb", "site_g", "site")), ("site_fb", ("site_fb",)), ("site_g", ("site_g",))):
        n, w, d = total(days, a, D, *chs), total(days, b - timedelta(days=6), b, *chs), total(days, D, D, *chs)
        pay = ratio(n["m"], n["ad"])
        tip = None
        if pay is not None and key in ("ig", "fb"):
            tip = ("ok", "+15–20%") if pay >= 3 else ("warn", "тримати") if pay >= 2.5 else ("bad", "−20%")
        elif pay is not None and key == "site":
            tip = ("warn", "тримати") if pay >= 1.5 else ("bad", "−20%")
        out.append({"key": key, "day": d["ad"], "now": n["ad"] / max(n["days"], 1), "was": w["ad"] / w["days"] if w["days"] else None, "pay": pay, "tip": tip})
    return out


def weeks(rows: list, end: date) -> Optional[dict]:
    """Замовлення кожного товару по тижнях (перший — найновіший). Немає повних 8 тижнів → None."""
    by = {r["day"]: r.get("vals") or {} for r in rows}
    span_ = [(end - timedelta(days=k)).isoformat() for k in range(7 * LOCO_WEEKS)]
    if any(d not in by for d in span_):
        return None
    out = {}
    for k, d in enumerate(span_):
        for key, (n, to, m, title) in by[d].items():
            x = out.setdefault(key, {"w": [0] * LOCO_WEEKS, "to": 0, "m": 0, "title": title})
            x["w"][k // 7] += n
            x["to"] += to
            x["m"] += m
    return out


def is_loco(x: dict) -> bool:
    return sum(x["w"]) / LOCO_WEEKS >= LOCO_AVG and min(x["w"]) >= LOCO_MIN


def locomotives(rows: list) -> Optional[dict]:
    if not rows:
        return None
    end = date.fromisoformat(max(r["day"] for r in rows))
    now, old = weeks(rows, end), weeks(rows, end - timedelta(days=28))
    if now is None:
        return None
    items = []
    for key, x in now.items():
        last, before = sum(x["w"][:2]) / 2, sum(x["w"][2:]) / (LOCO_WEEKS - 2)
        items.append({"key": key, **x, "avg": sum(x["w"]) / LOCO_WEEKS, "last": last,
                      "trend": "bad" if last < .7 * before else "ok" if last > 1.2 * before else "warn"})
    items.sort(key=lambda x: -x["avg"])
    loco = [x for x in items if is_loco(x)]
    to = sum(x["to"] for x in items) or 1
    return {"end": end, "items": loco, "big": sum(x["avg"] >= LOCO_BIG for x in loco), "share": sum(x["to"] for x in loco) / to,
            "was": sum(is_loco(x) for x in old.values()) if old else None,
            "next": [x for x in items if not is_loco(x) and sum(x["w"][:3]) / 3 >= LOCO_AVG]}


# ---------- постійні клієнтки: три показники (власник 18.12.2026) ----------

REPEAT_GOAL, NEW_GOOD, NEW_EDGE = 700, 2.0, 1.5  # повторних замовлень на місяць; маржа нової клієнтки за 90 днів на 1 ₴ реклами
FIRST_MIN = 100  # менше клієнток — частка надто випадкова


CH_SUM = {"all": (), "ig": ("ig",), "fb": ("fb",), "site": ("site_fb", "site_g", "site")}
CH_FROM = date(2026, 10, 1)  # з цього дня в РНП реклама повністю розкладена по каналах


def repeat_orders(days: dict, D: date) -> dict:
    """Повторні замовлення з РНП, разом і по каналах: з початку місяця, темп, ті самі числа й увесь попередній місяць."""
    first = D.replace(day=1)
    prev = first - timedelta(days=1)
    md = calendar.monthrange(D.year, D.month)[1]
    out = {}
    for ch, chs in CH_SUM.items():
        now = total(days, first, D, *chs)
        same = total(days, prev.replace(day=1), prev.replace(day=min(D.day, prev.day)), *chs)
        full = total(days, prev.replace(day=1), prev, *chs)
        out[ch] = {"now": now["rep"], "pace": now["rep"] / now["days"] * md if now["days"] >= MIN_DAYS else None,
                   "same": same["rep"] if same["days"] else None, "prev": full["rep"] if full["days"] >= prev.day - 1 else None}
    return out


def by_channel(rows: list, days: dict) -> Optional[dict]:
    """Нові клієнтки по каналах: маржа ÷ реклама каналу за ті самі дні. Спершу за 30 днів; щойно «дозріє» 31 день — за 90."""
    for n, need in ((90, 31), (30, 14)):
        r = {(x["day"], x["metric"]): x for x in rows}
        ready = [date.fromisoformat(d) for d, m in r if m == f"ltv{n}_ig"]
        ready = sorted(d for d in ready if d >= CH_FROM and d in days)
        if len(ready) < need:
            continue
        ready = [d for d in ready if d > ready[-1] - timedelta(days=60)]
        out = {"n": n, "a": ready[0], "b": ready[-1], "rows": {}}
        for ch, chs in CH_SUM.items():
            k = "" if ch == "all" else "_" + ch
            get = lambda m: [r[d.isoformat(), m] for d in ready if (d.isoformat(), m) in r]
            l, p = get(f"ltv{n}{k}"), get(f"repeat{n}{k}")
            g, c = sum(float(x["num"]) for x in l), sum(float(x["den"]) for x in l)
            ad = sum(days[d][q]["ad"] for d in ready for q in (chs or ("all",)))
            out["rows"][ch] = {"new": c, "cost": ratio(ad, c), "margin": ratio(g, c), "v": ratio(g, ad),
                               "back": ratio(sum(float(x["num"]) for x in p), sum(float(x["den"]) for x in p))}
        return out
    return None


def new_client(rows: list, ads: dict) -> Optional[dict]:
    """Маржа нової клієнтки за 90 днів ÷ реклама на одну нову клієнтку. Лише місяці, де всі дні вже «дозріли»."""
    by = {}
    for r in rows:
        if r["metric"] == "ltv90":
            x = by.setdefault(r["day"][:7], [0.0, 0.0, 0])
            x[0] += float(r["num"])
            x[1] += float(r["den"])
            x[2] += 1
    ready = [m for m in sorted(by) if by[m][2] == calendar.monthrange(int(m[:4]), int(m[5:]))[1] and by[m][1] and ads.get(m)]

    def part(ms):
        if len(ms) < 3:
            return None
        g, n, a = sum(by[m][0] for m in ms), sum(by[m][1] for m in ms), sum(ads[m] for m in ms)
        return {"v": g / a, "margin": g / n, "cost": a / n, "a": ms[0], "b": ms[-1]}
    if len(ready) < 3:
        return None
    return {"now": part(ready[-3:]), "was": part(ready[-6:-3]),
            "months": [{"m": m, "n": by[m][1], "margin": by[m][0] / by[m][1], "cost": ads[m] / by[m][1], "v": by[m][0] / ads[m]} for m in ready[-6:]]}


def first_products(rows: list) -> Optional[dict]:
    """Який товар був у першій покупці → частка клієнток, що купили знову за 90 днів. Останні 365 «дозрілих» днів."""
    part = [r for r in rows if r["metric"] == "first90"]
    if not part:
        return None
    end = date.fromisoformat(max(r["day"] for r in part))
    start = end - timedelta(days=364)
    part = [r for r in part if r["day"] >= start.isoformat()]
    out = {}
    for r in sorted(part, key=lambda r: r["day"]):
        for k, (n, rep, title) in (r["vals"] or {}).items():
            x = out.setdefault(k, {"key": k, "n": 0, "rep": 0})
            x["n"] += n
            x["rep"] += rep
            x["title"] = title
    items = sorted(({**x, "v": x["rep"] / x["n"]} for x in out.values() if x["n"] >= FIRST_MIN), key=lambda x: (-x["v"], -x["n"]))
    ids = [r for r in rows if r["metric"] == "repeat90" and start.isoformat() <= r["day"] <= end.isoformat()]
    den = sum(float(r["den"]) for r in ids)
    half = min(6, len(items) // 2)
    back = {}
    for ch in ("ig", "fb", "site"):
        p = [r for r in rows if r["metric"] == f"repeat90_{ch}" and start.isoformat() <= r["day"] <= end.isoformat()]
        n = sum(float(r["den"]) for r in p)
        back[ch] = {"n": n, "v": sum(float(r["num"]) for r in p) / n if n >= FIRST_MIN else None}
    return {"a": start, "b": end, "avg": sum(float(r["num"]) for r in ids) / den if den else None,
            "back": back, "top": items[:half], "low": items[-half:][::-1] if half else []}


# ---------- джерела ----------

def parse_ads_month(values: list) -> dict:
    """P&L → {"2026-08": реклама за місяць}: рядок «Інтернет-реклама», колонки за назвою місяця в шапці."""
    head = next((r for r in values if any("Січень 20" in str(c) for c in r)), None)
    line = next((r for r in values if r and str(r[0]).strip() == "Інтернет-реклама"), None)
    if not head or not line:
        return {}
    names = ("Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень", "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень")
    out = {}
    for c, t in enumerate(head):
        p = str(t).split()
        if len(p) == 2 and p[0] in names and p[1].isdigit() and c < len(line) and isinstance(line[c], (int, float)) and line[c]:
            out[f"{p[1]}-{names.index(p[0]) + 1:02}"] = abs(float(line[c]))
    return out


def fetch_ads_month(svc, cfg: dict) -> dict:
    """Немає доступу до P&L — показник просто не покажемо, решта дашборда працює."""
    if not cfg.get("pnl_sheet"):
        return {}
    try:
        return parse_ads_month(svc.values().get(spreadsheetId=cfg["pnl_sheet"], range="'P&L'!A1:BZ60",
                                                valueRenderOption="UNFORMATTED_VALUE").execute().get("values") or [])
    except Exception as e:  # noqa
        print(f"[dashboard] P&L: {type(e).__name__}", flush=True)
        return {}


COHORT_METRICS = ["repeat90", "ltv90", "first90", "repeat30"] + [f"{m}{n}{c}" for m in ("ltv", "repeat") for n in (30, 90) for c in ("_ig", "_fb", "_site")] + ["ltv30"]


def fetch_cohorts(today: date) -> list:
    """Когорти нових клієнток за 365 дозрілих днів (сторінками: Supabase віддає до 1000 рядків)."""
    from src.database.supabase_client import get_client
    out, i = [], 0
    while True:
        part = (get_client().table("satisfaction_daily").select("day,metric,num,den,vals").in_("metric", COHORT_METRICS)
                .gte("day", (today - timedelta(days=470)).isoformat()).order("day").order("metric").range(i, i + 999).execute().data or [])
        out += part
        i += 1000
        if len(part) < 1000:
            return out


def fetch_products(today: date) -> list:
    """Продажі товарів по днях (нічний показник products) для списку локомотивів."""
    from src.database.supabase_client import get_client
    return (get_client().table("satisfaction_daily").select("day,vals").eq("metric", "products")
            .gte("day", (today - timedelta(days=100)).isoformat()).order("day").limit(200).execute().data or [])


def fetch_regulars() -> Optional[dict]:
    """Останній готовий рядок regulars: {"day": дата, "months": [...]}."""
    from src.database.supabase_client import get_client
    r = (get_client().table("satisfaction_daily").select("day,vals").eq("metric", "regulars").order("day", desc=True).limit(1)
         .execute().data or [])
    return {"day": date.fromisoformat(r[0]["day"]), "months": r[0]["vals"]} if r else None


def fetch(today: Optional[date] = None) -> dict:
    from src.database.supabase_client import get_client
    from src.sheets.client import SHEET_NAMES, SheetsClient
    today = today or datetime.now(KYIV).date()
    cfg = load_config()
    svc = SheetsClient("google-service-account.json", cfg["rnp_sheet"])._service.spreadsheets()
    titles = {s["properties"]["title"] for s in svc.get(spreadsheetId=cfg["rnp_sheet"], fields="sheets.properties.title").execute()["sheets"]}
    months, m = [], today.replace(day=1)
    for _ in range(7):  # 90 днів дозрівання + 60 днів вікна по каналах
        if SHEET_NAMES[m.month] in titles:
            months.append(m)
        m = (m - timedelta(days=1)).replace(day=1)
    got = svc.values().batchGet(spreadsheetId=cfg["rnp_sheet"], ranges=[f"'{SHEET_NAMES[m.month]}'!A1:KZ60" for m in months],
                                valueRenderOption="UNFORMATTED_VALUE").execute()["valueRanges"]
    days = {}
    for m, v in zip(months, got):
        days.update(parse_month(v.get("values") or [], m.year, m.month, today))
    sat, i = [], 0
    while True:
        part = (get_client().table("satisfaction_daily").select("day,metric,num,den")
                .in_("metric", ["repeat90", "reply15", "ttn_next_day", "conv_ig", "conv_fb", "refusal", "direct_new"])
                .gte("day", (today - timedelta(days=200)).isoformat()).order("day").order("metric").range(i, i + 999).execute().data or [])
        sat += part
        i += 1000
        if len(part) < 1000:
            break
    return build(days, sat, cfg, today, fetch_products(today), fetch_cohorts(today), fetch_ads_month(svc, cfg), fetch_regulars())
