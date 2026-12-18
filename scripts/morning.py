"""Ранковий збір даних одним запуском — друкує лише ЗМІНИ.

  python scripts/morning.py                 # учора + перевірка 2 попередніх днів, усі блоки
  python scripts/morning.py --date 2026-10-13 --days 3 --only rnp,ads,pay,mgr [--dry]

Блоки:
  rnp — РНП «Рука на пульсі» (scripts/face_channels.py) за D-(days-1)…D; + рядок «позавчорашні замовлення
        з сайту, оплачені вчора» (створені D-1, підтверджені D) і як через них змінився ТО D-1 (користувач 10.11.2026);
        + перевірка старіших днів (до 14 днів назад): якщо там з'явилися оплачені замовлення (напр. «Очікуємо оплату»
        / «Новий» → «В роботі») або оплачені зникли — день перераховується й переписується (користувач 13.11.2026);
  ads — «Ефективність реклами 2»: вкладка «Сайт» за D-(days-1)…D, «Інстаграм» за D-1…D;
  pay — звірка передоплат з виписками ПриватБанку (scripts/payments_check.py) за D-(days-1)…D;
  mgr — «Звіт по менеджерам» по каналах (scripts/managers_sheet.py) за D-(days-1)…D, з листопада 2026;
        вкладку нового місяця створює сам.

Ручні рішення користувача — config/morning_overrides.json (винятки каналів, витрати зі скрінів,
підтверджені оплати). Стан попереднього запуску — data/morning_state.json (для звіту змін).
"""
import argparse
import asyncio
import contextlib
import io
import json
import os
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path.home() / "Documents" / "sitniks-analytics" / "data"  # постійна папка (скрипт часто запускається з worktree)
os.environ.setdefault("REPEAT_INDEX_PATH", str(DATA / "client_first_purchase.json"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import face_channels as fc  # noqa: E402
import managers_sheet as ms  # noqa: E402
import payments_check as pc  # noqa: E402

OVERRIDES = ROOT / "config" / "morning_overrides.json"
STATE = Path(os.getenv("MORNING_STATE_PATH", DATA / "morning_state.json"))
SHORT = {"Інстаграм": "Інст", "ФБ": "ФБ", "Сайт ФБ": "СайтФБ", "Сайт Гугл": "СайтГугл", "Сайт прямі": "СайтПрямі"}
RECHECK_DAYS = 14  # скільки днів назад шукати пізно оплачені замовлення (13.11.2026)
RECHECK_FROM = date(2026, 11, 6)  # раніше — ручні виправлення заявок у РНП (08.11), не переписуємо
MGR_START = date(2026, 11, 1)  # з листопада — нова мотивація по каналах (30.10.2026)
TRIAGE_TOL = 5  # ₴: у підказках платіж ≈ сума (напр. 8 320 за 8 317)
SUM_DIFF_HIDE = 50  # 🟠 «сума не збігається» до 50 ₴ — не друкуємо (користувач 16.11.2026)
SHEETS_PAUSE = 10  # квота Google Sheets: 60 читань/хв на сервісний акаунт


def short_label(k):
    """meta / skinone_catalog_2209 / 120260678712650059 / catalog (fbclid) → meta / catalog"""
    parts = [x.strip() for x in k.split(" (")[0].split("/")]
    return parts[0] if len(parts) == 1 else f"{parts[0]} / {parts[-1]}"


def money(x):
    return f"{x:,.2f}".replace(",", " ").replace(".", ",").replace(",00", "")


def retry(fn, *a, tries=3, **kw):
    for i in range(tries):
        try:
            return fn(*a, **kw)
        except Exception as e:  # Sitniks інколи рве з'єднання, Sheets — 429
            if i == tries - 1 or type(e).__name__ == "DateColumnMismatch":  # зсув розмітки — повтор не допоможе
                raise
            print(f"  … повтор після помилки {type(e).__name__}")
            time.sleep(20)


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default


def dash_meta():
    key = os.getenv("DASH_RNP_KEY") or getattr(fc.settings, "DASH_RNP_KEY", "")
    try:
        with urllib.request.urlopen(fc.DASH_URL.format(key=key), timeout=60) as r:
            d = json.load(r)
        return f"Meta {d['meta'].get('updatedAt')}, Google {d['google'].get('updatedAt')}"
    except Exception:
        return "недоступний"


# ─── РНП ────────────────────────────────────────────────────────────────
def rnp_day(day, ov, prev, dry):
    st = retry(lambda: asyncio.run(fc.collect(day, ov.get("rnp_site_channel"))))
    ads = fc.fetch_site_ads(day)
    manual = set(ov.get("rnp_manual_ads", {}).get(day.isoformat(), []))
    if not dry:
        with contextlib.redirect_stdout(io.StringIO()):  # без «→ колонка …»
            retry(fc.write, day, st, ads, skip_ad_channels=manual)
    cur = {ch: {"to": round(st[ch]["to"], 2), "sales": int(st[ch]["sales"]), "leads": int(st[ch]["leads"]),
                "orders": st["_orders"][ch],
                # подарунок від 3 000 ₴ (доставка + маска Biodance), відняті з маржі; для P&L доставку додати назад
                "ship": round(st[ch]["ship"], 2), "masks": int(st[ch]["masks"])} for ch in fc.CHANNELS}
    tot_to = sum(c["to"] for c in cur.values())
    tot_s = sum(c["sales"] for c in cur.values())
    head = f" {day:%d.%m}:"
    if not prev:
        chans = " · ".join(f"{SHORT[ch]} {money(cur[ch]['to'])}/{cur[ch]['sales']}" for ch in fc.CHANNELS)
        print(f"{head} ТО {money(tot_to)} ₴, продажі {tot_s}, заявки {sum(c['leads'] for c in cur.values())} | {chans}")
    else:
        lines = []
        for ch in fc.CHANNELS:
            a, b = prev.get(ch, {}).get("orders", {}), cur[ch]["orders"]
            ch_lines = [f"+№{n} {money(v)}" for n, v in b.items() if n not in a]
            ch_lines += [f"−№{n} {money(v)}" for n, v in a.items() if n not in b]
            ch_lines += [f"№{n} {money(a[n])}→{money(v)}" for n, v in b.items() if n in a and abs(a[n] - v) > 0.01]
            if ch_lines:
                d = cur[ch]["to"] - prev[ch]["to"]
                lines.append(f"{ch} {'+' if d >= 0 else '−'}{money(abs(d))} ₴ ({', '.join(ch_lines)})")
        p_to = sum(c["to"] for c in prev.values())
        if lines:
            print(f"{head} {'; '.join(lines)} → день {money(tot_to)} ₴ (було {money(p_to)}), продажі {tot_s}")
        else:
            print(f"{head} без змін ({money(tot_to)} ₴)")
    ad_txt = ", ".join(f"{SHORT[ch]} {money(float(v['spend']))} ₴" + (" [вручну, не чіпав]" if ch in manual else "")
                       for ch, v in ads.items())
    if ad_txt:
        print(f"        реклама сайту: {ad_txt}")
    return cur


def late_site_paid(created_day, prev_total, cur_total):
    """Замовлення з форми сайту, створені created_day і підтверджені (оплачені) наступного дня
    (день підтвердження = delivery.createdAt, як у managers_sheet.confirm_day)."""
    from src.sitniks.client import SitniksClient
    from src.analyzer.order_status import is_countable_order

    async def fetch():
        s = SitniksClient()
        try:
            a = ms.KIEV.localize(datetime(created_day.year, created_day.month, created_day.day))
            return await s.get_orders_exact(a, a + timedelta(days=1))
        finally:
            await s.close()
    paid_day = created_day + timedelta(days=1)
    late = [o for o in retry(lambda: asyncio.run(fetch()))
            if fc.SITE_PREFIX in (o.get("managerComment") or "") and is_countable_order(o)
            and ms.confirm_day(o) == paid_day]
    total = sum(float(o.get("totalPriceDiscount") or 0) for o in late)
    nums = ", ".join(f"№{o.get('orderNumber')} {money(float(o.get('totalPriceDiscount') or 0))}" for o in late)
    to_txt = ""
    if prev_total is not None and cur_total is not None:
        d = cur_total - prev_total
        to_txt = f" | ТО {created_day:%d.%m}: {money(prev_total)} → {money(cur_total)} ₴ ({'+' if d >= 0 else '−'}{money(abs(d))})"
    print(f" Сайт {created_day:%d.%m} → оплачено {paid_day:%d.%m}: {len(late)} замовл. на {money(total)} ₴"
          + (f" ({nums})" if nums else "") + to_txt)


def stale_rnp_days(first_checked, state_rnp):
    """Дні між (first_checked − RECHECK_DAYS) і first_checked−1, у яких набір врахованих (оплачених)
    замовлень відрізняється від збереженого стану — їх треба перерахувати."""
    from src.sitniks.client import SitniksClient
    from src.analyzer.order_status import is_countable_order
    start = max(first_checked - timedelta(days=RECHECK_DAYS), RECHECK_FROM)
    if start >= first_checked:
        return []

    async def fetch():
        s = SitniksClient()
        try:
            a = ms.KIEV.localize(datetime(start.year, start.month, start.day))
            b = ms.KIEV.localize(datetime(first_checked.year, first_checked.month, first_checked.day))
            return await s.get_orders_exact(a, b)
        finally:
            await s.close()
    now = {}
    for o in retry(lambda: asyncio.run(fetch())):
        if is_countable_order(o):
            d = datetime.fromisoformat(o["createdAt"].replace("Z", "+00:00")).astimezone(ms.KIEV).date().isoformat()
            now.setdefault(d, set()).add(str(o.get("orderNumber") or o.get("id")))
    out = []
    d = start
    while d < first_checked:
        prev = state_rnp.get(d.isoformat())
        if prev:
            had = {n for c in prev.values() for n in c.get("orders", {})}
            if had != now.get(d.isoformat(), set()):
                out.append(d)
        d += timedelta(days=1)
    return out


# ─── Ефективність реклами 2 ─────────────────────────────────────────────
def site_tab_day(day, prev, dry):
    from src.analyzer.site_orders import fetch_site_orders_for_date, group_by_ad_label
    from src.sheets.ads_sums import AdsSumsSheet, WEBSITE_SHEET_NAME
    orders = retry(lambda: asyncio.run(fetch_site_orders_for_date(day)))
    sums, _ = group_by_ad_label(orders)
    sums = {k: round(v, 2) for k, v in sums.items()}
    if not dry:
        sheet_id = os.getenv("ADS_SHEET_ID") or getattr(fc.settings, "ADS_SHEET_ID", "")
        retry(AdsSumsSheet(sheet_id, sheet_name=WEBSITE_SHEET_NAME).write_day, day, sums)
    total = sum(sums.values())
    if prev is None:
        print(f" Сайт {day:%d.%m}: {len(orders)} замовл., {money(total)} ₴ — "
              + "; ".join(f"{short_label(k)} {money(v)}" for k, v in sorted(sums.items(), key=lambda x: -x[1])))
    else:
        diff = [f"{short_label(k)}: {money(prev.get(k, 0))}→{money(sums.get(k, 0))}"
                for k in sorted(set(sums) | set(prev)) if abs(prev.get(k, 0) - sums.get(k, 0)) > 0.01]
        print(f" Сайт {day:%d.%m}: " + ("; ".join(diff) + f" → {money(total)} ₴" if diff else f"без змін ({money(total)} ₴)"))
    return sums


def insta_tab_day(day, prev, dry):
    from src.sheets.ads_sums import write_daily_sums_to_sheet
    if dry:
        print(f" Інстаграм {day:%d.%m}: пропущено (--dry)")
        return prev
    r = retry(lambda: asyncio.run(write_daily_sums_to_sheet(day)))
    total = round(r.get("total_sum", 0), 2)
    if prev is not None and abs(prev - total) <= 0.01:
        print(f" Інстаграм {day:%d.%m}: без змін ({money(total)} ₴)")
    else:
        was = f" (було {money(prev)})" if prev is not None else ""
        print(f" Інстаграм {day:%d.%m}: {money(total)} ₴, міток {r.get('ads_written')}, "
              f"стара атрибуція {money(r.get('stale_added_to_direct') or 0)}{was}")
    return total


# ─── Оплати ──────────────────────────────────────────────────────────────
def payments(d1, d2, ov, prev_state):
    """Повертає новий стан звірки (передоплати, відкриті неоплачені) для data/morning_state.json."""
    res = retry(pc.check, d1, d2, pc.DEFAULT_DIR, ov.get("payments_confirmed", []), ov.get("payments_resolved", []),
                prev_state)
    n = len(res["ok"]) + len(res["sum_diff"]) + len(res["other_payer"]) + len(res["unpaid"]) + len(res["confirmed"])
    print(f" Передоплат {n}: ✅ {len(res['ok'])}, ☑️ підтверджено вручну {len(res['confirmed'])}, "
          f"накладений платіж {len(res['cod_only'])}")
    for r, p in res["other_payer"]:
        print(f"  🟡 №{r['n']} {r['client']} {money(r['expected'])} ← {p['payer']} ({p['dt']})")
    small = [x for x in res["sum_diff"] if abs(x[1]["amount"] - x[0]["expected"]) <= SUM_DIFF_HIDE]
    for r, p in res["sum_diff"]:  # noqa
        if abs(p["amount"] - r["expected"]) > SUM_DIFF_HIDE:
            print(f"  🟠 №{r['n']} {r['client']}: треба {money(r['expected'])}, прийшло {money(p['amount'])} ({p['dt']})")
    if small:
        print(f"  (ще {len(small)} з різницею до {SUM_DIFF_HIDE} ₴ — не показую)")
    for r, ps in res.get("cod_paid", []):
        print(f"  ⚠️ №{r['n']} {r['client']}: у Sitniks без передоплати (накладений {money(r['total'])}), "
              f"а надійшло {money(sum(p['amount'] for p in ps))} ₴ — подвійна оплата?")
    for r, p in res.get("recovered", []):
        print(f"  ✅ раніше без оплати №{r['n']} {r['client']} {money(r['expected'])} ← {p['payer']} ({p['dt']})")
    for r in sorted(res["unpaid"], key=lambda r: (r["day"], r["n"])):
        note = (" — передоплату змінено в Sitniks" if str(r["n"]) in res.get("changed", ())
                else " — з минулих днів" if r.get("ext") else "")
        print(f"  ❌ {r['day']:%d.%m}{note} №{r['n']} {r['client']} {r['phone']} — {money(r['expected'])} ₴ ({r['status']})")
    for p in res["unknown_payments"]:
        print(f"  ❓ {money(p['amount'])} ₴ {p['payer']} ({p['acct'].split()[1] if ' ' in p['acct'] else p['acct']}, {p['dt']})")
    try:
        triage(res)
    except Exception as e:  # підказки — не критично для звіту
        print(f"  (підказки по оплатах не вдались: {type(e).__name__}: {e})")
    return res["state"]


# Власні замовлення менеджерок у статистику не рахуємо (користувач 25.11.2026). Збіг = прізвище + ім'я
# (основи слів) або телефон. Додаткові телефони — config/morning_overrides.json → "manager_phones": {"Даша": ["0930787395"]}.
MANAGER_SELF = {
    "Даша": (("кокшаров",), ("даш", "дар")),
    "Віка": (("тумаш",), ("вік", "вiк")),
    "Ліза": (("чернявськ", "чернявск"), ("єлизав", "лиза", "ліза", "елизав", "лиз")),
    "Діана": (("кириченк",), ("діан", "диан")),
}
MANAGER_PHONES = {"Ліза": ["0634729387"], "Даша": ["0930787395"]}


def own_orders_check(d1, d2, ov):
    """Підказка: замовлення за d1…d2, де клієнтка — сама менеджерка, а № ще не в mgr_exclude_orders."""
    from src.sitniks.client import SitniksClient
    excl = {str(x) for x in ov.get("mgr_exclude_orders", [])}
    phones = {m: {p[-9:] for p in ps} for m, ps in MANAGER_PHONES.items()}
    for m, ps in (ov.get("manager_phones") or {}).items():
        phones.setdefault(m, set()).update(p[-9:] for p in ps)

    async def fetch():
        s = SitniksClient()
        try:
            return await s.get_orders_exact(ms.KIEV.localize(datetime(d1.year, d1.month, d1.day)),
                                            ms.KIEV.localize(datetime(d2.year, d2.month, d2.day)) + timedelta(days=1))
        finally:
            await s.close()
    found = []
    for o in retry(lambda: asyncio.run(fetch())):
        n = str(o.get("orderNumber"))
        if n in excl:
            continue
        c = o.get("client") or {}
        name = (c.get("fullname") or "").lower().replace("'", "").replace("’", "")
        tokens = re.findall(r"\w+", name)
        ph = re.sub(r"\D", "", str(c.get("phone") or ""))[-9:]
        for m, (sur, first) in MANAGER_SELF.items():
            by_name = any(t.startswith(sur) for t in tokens) and any(t.startswith(first) for t in tokens)
            if by_name or (ph and ph in phones.get(m, ())):
                found.append(f"№{n} {c.get('fullname','').strip()} ({float(o.get('totalPriceDiscount') or 0):,.0f} ₴) — схоже на {m}".replace(",", " "))
                break
    for f in found:
        print(f"  ⚠️ Власне замовлення менеджерки? {f} → якщо так, додати в mgr_exclude_orders")


REQUISITES_RE = re.compile(r"UA\s?\d{2}(?:\s?\d){25}|(?<!\d)\d{4}(?:[\s-]?\d{4}){3}(?!\d)|отримувач|реквізит"
                           r"|privat24\.ua/payments|пол[іе]\s+суми", re.I)  # з 18.12.2026 — саме посилання без реквізитів


def receipt_times(msgs, lo):
    """Час квитанцій у чаті: вкладення від КЛІЄНТА (без managerName), надіслане після того, як менеджерка
    дала реквізити (IBAN / номер картки / «Найменування отримувача») або посилання на оплату, або PDF-документ від клієнта.
    Фото товарів від менеджерки й фото шкіри до реквізитів — не квитанції (користувач 22.11.2026)."""
    out, req_at = [], None
    for m in sorted(msgs, key=lambda m: m.get("createdAt", "")):
        t = datetime.fromisoformat(m["createdAt"].replace("Z", "+00:00")).astimezone(ms.KIEV)
        if m.get("managerName"):
            if REQUISITES_RE.search(m.get("text") or ""):
                req_at = t
            continue
        if not m.get("attachmentUrl") or m.get("createdAt", "") < lo.isoformat():
            continue
        is_doc = (m.get("messageType") or "").lower() in ("file", "document") or ".pdf" in m["attachmentUrl"].lower()
        if is_doc or (req_at and (t - req_at) <= timedelta(days=3)):
            out.append(t)
    return out


def triage(res):
    """Підказки: для кожного ❌ — невідомі платежі, що підходять за сумою (і сума двох платежів), з часом скріну
    в чаті замовлення; для кожного ❓ — замовлення з такою передоплатою/сумою ±1 день і скрін у чаті поруч за часом.
    Скрін = повідомлення з вкладенням у чаті замовлення (користувач 16.11.2026: менше ручного пошуку)."""
    unpaid, unknown = res["unpaid"], res["unknown_payments"]
    if not unpaid and not unknown:
        return
    from src.sitniks.client import SitniksClient
    pdt = lambda p: ms.KIEV.localize(datetime.strptime(p["dt"], "%d.%m.%Y %H:%M"))
    days = [r["day"] for r in unpaid] + [p["date"] for p in unknown]
    lo, hi = min(days) - timedelta(days=1), max(days) + timedelta(days=2)

    async def fetch():
        s = SitniksClient()
        try:
            orders = await s.get_orders_exact(ms.KIEV.localize(datetime(lo.year, lo.month, lo.day)),
                                              ms.KIEV.localize(datetime(hi.year, hi.month, hi.day)))
            shots = {}
            for o in orders:
                cid = o.get("chatId")
                if not cid:
                    continue
                msgs = await s.get_chat_messages(cid)
                shots[str(o.get("orderNumber"))] = receipt_times(msgs, lo)
            return orders, shots
        finally:
            await s.close()
    orders, shots = retry(lambda: asyncio.run(fetch()))
    byn = {str(o.get("orderNumber")): o for o in orders}

    def near_shot(n, t, before=90, after=60):
        """Найближчий за часом скрін у чаті замовлення: платіж до 90 хв після скріну або до 60 хв раніше."""
        best = None
        for sh in shots.get(str(n), []):
            dm = (t - sh).total_seconds() / 60
            if -after <= dm <= before and (best is None or abs(dm) < abs((t - best).total_seconds() / 60)):
                best = sh
        return best
    gap = lambda sh, t: abs((t - sh).total_seconds() / 60) if sh else 9999
    print(" Підказки по оплатах:")
    for r in sorted(unpaid, key=lambda r: (r["day"], r["n"])):
        cand = []
        for p in unknown:
            if abs(p["amount"] - r["expected"]) <= TRIAGE_TOL and abs((p["date"] - r["day"]).days) <= 1:
                sh = near_shot(r["n"], pdt(p))
                cand.append((gap(sh, pdt(p)), f"{money(p['amount'])} ₴ {p['payer']} {p['dt'][:5]} {p['dt'][-5:]}"
                             + (f" — квитанція в чаті {sh:%H:%M} ✓" if sh else "")))
        for i, a in enumerate(unknown):  # оплата двома частинами
            for b in unknown[i + 1:]:
                if abs(a["amount"] + b["amount"] - r["expected"]) <= TRIAGE_TOL and abs((a["date"] - r["day"]).days) <= 1:
                    cand.append((5000, f"{money(a['amount'])} + {money(b['amount'])} ₴ ({a['payer']} {a['dt'][-5:]}, {b['payer']} {b['dt'][-5:]})"))
        sh = shots.get(str(r["n"]), [])
        tail = f"квитанції в чаті: {', '.join(f'{x:%d.%m %H:%M}' for x in sh[-3:])}" if sh else "квитанцій у чаті немає / чат не прив'язаний"
        txt = "; ".join(c for _, c in sorted(cand)[:3]) or "збігів серед невідомих платежів немає"
        print(f"  ❌ №{r['n']} {r['client']}: {txt} | {tail}")
    # Уже оплачені замовлення не пропонуємо для невідомих платежів (№19425 Брус: передоплата 200 прийшла,
    # а скрипт підсовував його під 1 162 ₴ Баришенських лише за повною сумою 1 165 — користувач 26.11.2026).
    paid = ({str(r["n"]) for k in ("ok", "sum_diff", "other_payer", "recovered") for r, _ in res.get(k, [])}
            | {str(r["n"]) for r in res.get("confirmed", [])})
    open_n = {str(r["n"]) for r in unpaid}
    for p in unknown:
        t, cand = pdt(p), []
        for n, o in byn.items():
            pre = float((o.get("payment") or {}).get("amount") or 0)
            tot = float(o.get("totalPriceDiscount") or 0)
            if n in paid:
                continue
            by_pre = abs(pre - p["amount"]) <= TRIAGE_TOL
            # за повною сумою — лише якщо передоплати в Sitniks немає або вона ще не знайдена у виписці
            by_tot = abs(tot - p["amount"]) <= TRIAGE_TOL and (not pre or n in open_n)
            if not (by_pre or by_tot):
                continue
            cr = datetime.fromisoformat(o["createdAt"].replace("Z", "+00:00")).astimezone(ms.KIEV)
            if abs((cr.date() - p["date"]).days) > 1:
                continue
            sh = near_shot(n, t)
            nm = ((o.get("client") or {}).get("fullname") or "").strip()
            st = ((o.get("status") or {}).get("title") or "").strip()
            cand.append((gap(sh, t), f"№{n} {nm} ({st})" + (f" — квитанція {sh:%H:%M} ✓" if sh else "")))
        txt = "; ".join(c for _, c in sorted(cand)[:3]) or "замовлень з такою сумою немає"
        print(f"  ❓ {money(p['amount'])} ₴ {p['payer']} {p['dt']}: {txt}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--only", default="rnp,ads,pay,mgr")
    ap.add_argument("--dry", action="store_true", help="нічого не писати в таблиці")
    a = ap.parse_args()
    blocks = set(a.only.split(","))
    days = [a.date - timedelta(days=i) for i in range(a.days - 1, -1, -1)]
    ov = load_json(OVERRIDES, {})
    state = load_json(STATE, {})
    for k in ("rnp", "site", "insta"):
        state.setdefault(k, {})

    if "rnp" in blocks:
        print(f"РНП (дашборд: {dash_meta()})")
        for i, d in enumerate(days):
            if i:
                time.sleep(SHEETS_PAUSE)
            prev_rnp = state["rnp"].get(d.isoformat())
            state["rnp"][d.isoformat()] = rnp_day(d, ov, prev_rnp, a.dry)
            if d == a.date - timedelta(days=1):  # позавчора: що з нього оплатили вчора
                tot = lambda x: round(sum(c["to"] for c in x.values()), 2) if x else None
                late_site_paid(d, tot(prev_rnp), tot(state["rnp"][d.isoformat()]))
        stale = stale_rnp_days(days[0], state["rnp"])
        if stale:
            print(f" Старіші дні зі зміною оплачених замовлень: {', '.join(f'{d:%d.%m}' for d in stale)} — перераховую")
        for d in stale:
            time.sleep(SHEETS_PAUSE)
            state["rnp"][d.isoformat()] = rnp_day(d, ov, state["rnp"].get(d.isoformat()), a.dry)
    if "ads" in blocks:
        print("Ефективність реклами 2")
        for d in days:
            time.sleep(SHEETS_PAUSE if "rnp" in blocks or d != days[0] else 0)
            state["site"][d.isoformat()] = site_tab_day(d, state["site"].get(d.isoformat()), a.dry)
        # «Інстаграм»: учора + перевірка позавчора (замовлення підтверджують із запізненням)
        for d in [a.date - timedelta(days=i) for i in (1, 0)]:
            time.sleep(SHEETS_PAUSE)
            state["insta"][d.isoformat()] = insta_tab_day(d, state["insta"].get(d.isoformat()), a.dry)
    if "pay" in blocks:
        print(f"Оплати {days[0]:%d.%m}–{days[-1]:%d.%m}")
        state["pay"] = payments(days[0], days[-1], ov, state.get("pay"))
    if "mgr" in blocks:
        # mgr_move_day: {"2026-11-12": {"Даша": "2026-11-13"}} — дані менеджерки за день переносимо на інший
        # (напр. вона не працювала, а замовлення/чати зарахувались через пізню оплату; користувач 14.11.2026)
        moves = ov.get("mgr_move_day", {})
        mgr_days = [d for d in days if d >= MGR_START]
        for src, mm in moves.items():
            for t in mm.values():
                if date.fromisoformat(src) in mgr_days and date.fromisoformat(t) not in mgr_days:
                    mgr_days.append(date.fromisoformat(t))
        mgr_days.sort()
        cache = {}

        def mgr_data(day):
            if day not in cache:
                cache[day] = retry(lambda: asyncio.run(ms.collect(day, ov.get("mgr_exclude_orders", []), ov.get("mgr_order_day", {}))))
            return cache[day]
        if mgr_days:
            print("Звіт по менеджерам")
            try:
                own_orders_check(mgr_days[0], mgr_days[-1], ov)
            except Exception as e:  # перевірка — підказка, не критично
                print(f"  (перевірка власних замовлень менеджерок не вдалась: {type(e).__name__}: {e})")
        for d in mgr_days:
            if not a.dry and not ms.has_channel_tab(d):
                ms.create_month(d.year, d.month)
            data = {m: v for m, v in mgr_data(d).items() if m not in moves.get(d.isoformat(), {})}
            for src, mm in moves.items():
                for m, t in mm.items():
                    if t != d.isoformat() or m not in mgr_data(date.fromisoformat(src)):
                        continue
                    add = mgr_data(date.fromisoformat(src))[m]
                    cur = data.setdefault(m, {**{ch: {"L": 0, "S": 0, "TO": 0.0} for ch in ms.CHANNELS}, "rep": 0, "items": 0})
                    cur = data[m] = {**{ch: dict(cur[ch]) for ch in ms.CHANNELS}, "rep": cur["rep"], "items": cur["items"]}
                    for ch in ms.CHANNELS:
                        for k in ("L", "S", "TO"):
                            cur[ch][k] += add[ch][k]
                    cur["rep"] += add["rep"]
                    cur["items"] += add["items"]
                    print(f"  ↪ {m}: дані за {date.fromisoformat(src):%d.%m} перенесено на {d:%d.%m}")
            ms.show(d, data)
            if not a.dry:
                ms.write(d, data)
    if not a.dry:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
