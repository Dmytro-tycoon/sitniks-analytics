"""Сторінка дашборда: один HTML, гама «Шавлія» (власник 18.12.2026). Порядок: рішення → що впливає → усі показники."""
from __future__ import annotations

import re
from datetime import timedelta
from html import escape as e

from src.dashboard.charts import CSS as CHART_CSS, regulars
from src.dashboard.data import FIRST_MIN, NEW_EDGE, NEW_GOOD, REPEAT_GOAL, actions, grade, ratio

MON = ("січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада", "грудня")
NOM = ("Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень", "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень")
WORD = {"ok": "у нормі", "warn": "увага", "bad": "погано", "wait": "немає даних"}


NAMES = {"U-5": "Крем Bio Renaturation Repair", "U-12": "Крем для очей Bio Renaturation", "AG-1": "Крем SPF 50+ AG Skin", "U-23": "Крем з вітаміном К",
         "U-29": "Ламелярний крем Azulene Cica", "U-40": "Кушон Bloomveil", "U-3": "Кремова сироватка Calming K", "U-15": "Тонер Bio Renaturation",
         "U-13": "Сироватка Bio Renaturation", "U-14": "Тонер Bio Moisturizing Hyaluron", "U-65": "Крем з вітаміном К, лімітований", "U-59": "Есенція Azulene Cica",
         "U-6": "Крем Bio Moisturizing Hyaluron", "U-26": "Тонер Barrier K Mist", "U-21": "Гель для вмивання Foaming K", "U-31": "Маска Tone Up Whitening", "U-9": "Гель для вмивання Bio Repair",
         "U-20": "Гель Bio Intensive для проблемної шкіри", "R-32": "Крем для повік Golden Age", "R-33": "Маска з вугіллям Propiguard",
         "АНТИОКСИДАНТНИЙ УЛЬТРАЗАХИСНИЙ КРЕМ OIL-FREE SPF 80 illumination": "Крем SPF 80 Oil-Free S4D"}
CHAN = {"all": "Разом", "ig": "Instagram", "fb": "Facebook", "site": "Сайт разом", "site_fb": "з Meta", "site_g": "з Google"}


def product_name(x):
    if x["key"] in NAMES or " " in x["key"]:
        return NAMES.get(x["key"], x["key"])
    t = re.sub(r"О-П\s*|\(.*|,?\s*\d+\s*(мл|г)\b.*", "", x["title"]).strip(" ,")
    return (t[:57].rsplit(" ", 1)[0] + "…") if len(t) > 60 else t or x["key"]


def growth(x):
    """Блок «Важелі росту»: рекламний бюджет і локомотиви."""
    g, rows, L = x["growth"], x["budget"], x["loco"]
    cell = lambda r: (f'<tr class="{"sub" if r["key"].startswith("site_") else "sum" if r["key"] == "all" else ""}"><th scope="row">{CHAN[r["key"]]}</th><td>{full(r["now"])}</td><td>{full(r["day"])}</td>'
                      f'<td>{full(r["was"]) if r["was"] is not None else "немає"}</td><td>{dec(r["pay"])}</td><td>{chip(*r["tip"]) if r["tip"] else ""}</td></tr>')
    tot, goal = rows[0]["now"], g.get("budget_day")
    bar = lambda v, t: f'<div class="bar"><i style="width:{min(100, 100 * v / t):.0f}%"></i></div>' if t else ""
    left = (f'<section class="card grow"><h3>Рекламний бюджет</h3><p class="num">{full(tot)} <small>на день, {span(x["D"] - timedelta(days=6), x["D"])}</small></p>{bar(tot, goal)}'
            + (f'<p class="mut">Ціль {full(goal)} на день за окупності від {dec(g["pay"])}</p>' if goal else "")
            + '<table class="gt"><thead><tr>' + "".join(f'<th scope="col">{c}</th>' for c in ("Канал", "На день", f"{x['D']:%d.%m}", "Тиждень тому", "Окупність", "Порада")) + "</tr></thead><tbody>"
            + "".join(cell(r) for r in rows[1:] + rows[:1]) + '</tbody></table><p class="mut note2">Окупність за 7 днів. Порада: від 3 піднімати, 2,5–3 тримати, нижче зменшувати; для сайту межа 1,5.</p></section>')
    if not L:
        return left + '<section class="card grow"><h3>Товари-локомотиви</h3><p class="mut">Ще збираємо продажі за 8 тижнів.</p></section>'
    n, t = len(L["items"]), g.get("loco")
    tr = {"ok": "росте", "warn": "стабільно", "bad": "падає"}
    li = lambda i: f'<li><span>{e(product_name(i))}<small>{i["avg"]:.0f} на тиждень, тепер {i["last"]:.0f}</small></span>{chip("wait" if i["trend"] == "warn" else i["trend"], tr[i["trend"]])}</li>'
    big = f" з {g['big']}" if g.get("big") else ""
    was = f", чотири тижні тому {L['was']}" if L["was"] is not None else ""
    return left + (f'<section class="card grow"><h3>Товари-локомотиви</h3><p class="num">{n}{f" <small>з {t}</small>" if t else ""}<small>, великих {L["big"]}{big}</small></p>{bar(n, t)}'
                   f'<p class="mut">Дають {pct(L["share"])} обороту{was}</p><ul>{"".join(li(i) for i in L["items"])}</ul>'
                   + (f'<p class="next"><strong>Можуть стати локомотивами:</strong> {e(", ".join(product_name(i) for i in L["next"]))}</p>' if L["next"] else "")
                   + '<p class="mut note2">Локомотив: від 7 замовлень на тиждень протягом 8 тижнів, без провалів. Великий: від 40. «Тепер» – середнє за останні два тижні.</p></section>')


def loyal(x):
    """Блок «Постійні клієнтки»: повторні замовлення, вигідність нової клієнтки, після якого товару повертаються."""
    R, c, k, f = x["repeat"], x["client"], x["channels"], x["first_products"]
    r, prev = R["all"], NOM[x["prev_end"].month - 1]
    mon = lambda m: NOM[int(m[5:]) - 1]
    num = lambda v: "немає" if v is None else f"{v:.0f}"
    tab = lambda head, body, cls="": (f'<table class="gt nc {cls}"><thead><tr>' + "".join(f'<th scope="col">{h}</th>' for h in head) + "</tr></thead><tbody>"
                              + "".join(f'<tr class="{"sum" if t[0] == "Разом" else ""}"><th scope="row">{t[0]}</th>' + "".join(f"<td>{v}</td>" for v in t[1:]) + "</tr>" for t in body) + "</tbody></table>")
    order = ("ig", "fb", "site", "all")
    name = {**CHAN, "site": "Сайт"}
    st = grade(r["pace"], REPEAT_GOAL, r["prev"] or REPEAT_GOAL)
    word = {"ok": "ціль виконуємо", "warn": f"більше, ніж {prev.lower()}", "bad": f"менше, ніж {prev.lower()}" if r["prev"] else "менше цілі", "wait": "прогноз з 5-го дня"}[st]
    pace = f"За таким темпом за місяць буде {r['pace']:.0f}, ціль {REPEAT_GOAL}" if r["pace"] is not None else f"Ціль {REPEAT_GOAL} на місяць"
    out = (f'<section class="card half"><h3>Повторні замовлення за місяць</h3><p class="num">{r["now"]:.0f} <small>за {span(x["first"], x["D"])}</small></p>'
           f'<div class="bar"><i style="width:{min(100, 100 * r["now"] / REPEAT_GOAL):.0f}%"></i></div><p class="mut">{pace}</p><p>{chip(st, word)}</p>'
           + tab(("Канал", "Зараз", "Темп на місяць", f"{prev}, ті самі числа", f"{prev}, весь"), [(name[q], *(num(R[q][z]) for z in ("now", "pace", "same", "prev"))) for q in order], "h3")
           + '<p class="mut note2">Канал, через який оформили саме повторне замовлення.</p></section>')
    out += '<section class="card half"><h3>Скільки приносить нова клієнтка на 1 ₴ реклами</h3>'
    if c:
        n, w = c["now"], c["was"]
        g = grade(n["v"], NEW_GOOD, NEW_EDGE)
        tip = {"ok": "можна збільшувати рекламу", "warn": "бюджет тримати", "bad": "реклама задорога"}[g]
        was = f', {mon(w["a"]).lower()}–{mon(w["b"]).lower()} було {dec(w["v"], 1)} ₴' if w else ""
        out += (f'<p class="num">{dec(n["v"], 1)} ₴ <small>за 90 днів, {mon(n["a"]).lower()}–{mon(n["b"]).lower()}{was}</small></p><p>{chip(g, tip)}</p>'
                + tab(("Місяць", "На 1 ₴", "Реклама на нову", "Маржа за 90 днів"), [(mon(m["m"]), f'{dec(m["v"], 1)} ₴', full(m["cost"]), full(m["margin"])) for m in c["months"]])
                + f'<p class="mut note2">Від {dec(NEW_GOOD, 0)} можна збільшувати рекламу, {dec(NEW_EDGE, 1)}–{dec(NEW_GOOD, 0)} тримати, менше зменшувати. Місяць з’являється, коли мине 90 днів після його кінця.</p></section>')
    else:
        out += '<p class="mut">Ще немає даних.</p></section>'
    if k:
        cash = lambda v: "немає" if v is None else full(v)
        early = " Це ранній сигнал: за 90 днів цифри будуть вищі. Межі 1,5 і 2 сюди не підходять." if k["n"] == 30 else ""
        out += (f'<section class="card grow"><h3>Нові клієнтки по каналах, за перші {k["n"]} днів</h3><p class="mut">Перша покупка {span(k["a"], k["b"])}</p>'
                + tab(("Канал", "На 1 ₴", "Нових", "Реклама на нову", f"Маржа за {k['n']} днів", "Повернулись"),
                      [(name[q], f'{dec(v["v"], 1)} ₴' if v["v"] is not None else "немає", num(v["new"]), cash(v["cost"]), cash(v["margin"]), pct(v["back"])) for q in order for v in (k["rows"][q],)], "h5")
                + f'<p class="mut note2">Канал першого замовлення. До нових входять і ті, хто прийшов без реклами, тому в Instagram цифра трохи завищена.{early}</p></section>')
    if f and f["top"]:
        li = lambda i: f'<li><span>{e(product_name(i))}<small>{i["n"]} клієнток</small></span><strong>{100 * i["v"]:.0f}%</strong></li>'
        col = lambda h, its: f'<div><h4>{h}</h4><ul>{"".join(map(li, its))}</ul></div>'
        back = ", ".join(f'{name[q]} {pct(v["v"])}' if v["v"] is not None else f'{name[q]} – ще мало даних' for q, v in f["back"].items())
        avg = f'У середньому повертаються {pct(f["avg"])}: {back}. ' if f["avg"] is not None else ""
        out += (f'<section class="card grow"><h3>Після якого товару клієнтки повертаються</h3><p class="mut">{avg}Перша покупка {f["a"]:%d.%m.%Y}–{f["b"]:%d.%m.%Y}</p>'
                f'<div class="two">{col("Найчастіше", f["top"])}{col("Найрідше", f["low"])}</div>'
                f'<p class="mut note2">Частка клієнток, які за 90 днів після першої покупки купили будь-що ще. Лише товари, з яких почали від {FIRST_MIN} клієнток. Це підказка, а не доказ: на повернення впливає і решта засобів у замовленні.</p></section>')
    return out


def dec(v, n=2):
    return "немає" if v is None else f"{v:.{n}f}".replace(".", ",")


def pct(v):
    return "немає" if v is None else dec(100 * v, 1).removesuffix(",0") + "%"


def money(v):
    return (f"{v / 1000:,.0f}".replace(",", " ") + " тис. ₴") if abs(v) >= 10000 else f"{v:,.0f}".replace(",", " ") + " ₴"


def full(v):
    return f"{v:,.0f}".replace(",", " ") + " ₴"


def dm(d):
    return f"{d.day} {MON[d.month - 1]}"


def span(a, b):
    return dm(a) if a == b else f"{a.day}–{dm(b)}" if a.month == b.month else f"{dm(a)} – {dm(b)}"


def short(a, b):
    return f"{a.day}–{b:%d.%m}" if a.month == b.month else f"{a:%d.%m}–{b:%d.%m}"


def chip(s, t=None):
    return f'<span class="chip {s}">{e(t or WORD[s])}</span>'


CSS = """
:root{--ink:#1b2a21;--bg:#f5f7f2;--panel:#cbdcc9;--ad:#5e9270;--bad:#a3223f;--badb:#fae2e4;--ok:#17604a;--okb:#d9ece2;--warn:#805000;--warnb:#f7e8cb;--mut:#58645c;--mutb:#e7eae4;--line:#d8ded5;--pad:clamp(16px,3.2vw,40px)}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:400 16px/1.45 Onest,system-ui,sans-serif;font-variant-numeric:tabular-nums}
h1,h2,h3,p,ol,dl,dd{margin:0;padding:0}h1{font-size:clamp(34px,3.5vw,44px);line-height:1.08;text-wrap:balance}h2{font-size:30px;line-height:1.15}h3{font-size:21px;line-height:1.2}
.wrap{max-width:1440px;margin:auto}.mut{color:var(--mut)}.row{display:flex;justify-content:space-between;gap:6px 16px;flex-wrap:wrap}
.top{display:flex;flex-wrap:wrap}.left{flex:1 1 340px;min-width:0;background:var(--panel);padding:40px var(--pad);display:flex;flex-direction:column;gap:22px}
.right{flex:2 1 340px;min-width:0;padding:40px var(--pad);display:flex;flex-direction:column;gap:32px}.right h3{margin-bottom:16px}
.bar{height:14px;border-radius:99px;background:#fff;overflow:hidden;margin-bottom:10px}.bar i{display:block;height:100%;background:var(--ink);border-radius:99px}
dl div{display:flex;justify-content:space-between;gap:12px;padding:10px 0;border-top:1px solid var(--ink)}dd{font-weight:700;text-align:right}
.chart{display:flex;align-items:flex-end;gap:clamp(2px,.45vw,6px);margin-top:10px}.chart div{flex:1 1 0;min-width:0;text-align:center;font-size:12px}
.chart b{display:flex;align-items:flex-end;background:var(--ink);border-radius:4px 4px 0 0;margin-bottom:6px}.chart u{display:block;width:100%;background:var(--ad)}.chart .last b{background:var(--bad)}
.big{display:flex;flex-wrap:wrap;gap:24px}.big>div{flex:1 1 140px;min-width:0}.big strong{display:block;font-size:30px;line-height:1.1;margin-bottom:4px}.big .chip{margin-top:8px}
ol{list-style:none;border-bottom:1px solid var(--ink)}ol li{display:flex;flex-wrap:wrap;gap:8px 28px;padding:20px 0;border-top:1px solid var(--ink)}ol li>div{flex:1 1 260px;min-width:0}ol li>p{flex:0 1 240px;font-weight:600}ol strong{display:block;font-size:22px;line-height:1.25;margin-bottom:4px}
.chips{display:flex;flex-wrap:wrap;gap:10px}.chip{display:inline-block;white-space:nowrap;padding:3px 10px;border-radius:99px;font-size:13px;font-weight:600}
.ok{background:var(--okb);color:var(--ok)}.warn{background:var(--warnb);color:var(--warn)}.bad{background:var(--badb);color:var(--bad)}.wait{background:var(--mutb);color:var(--mut)}
.sec{padding:44px var(--pad) 0}.sec>.row{align-items:baseline;margin-bottom:18px}.cards{display:flex;flex-wrap:wrap;gap:20px}.card{background:#fff;border-radius:16px;padding:22px 24px 12px;flex:1 1 300px;min-width:0}.card>p{margin:2px 0 14px;font-size:15px}
.kv{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:13px 0;border-top:1px solid var(--line)}.kv>div:first-child{min-width:0;font-weight:500}.kv small{display:block;font-size:14px;font-weight:400;color:var(--mut)}.kv>div:last-child{text-align:right;flex:none}.kv strong{display:block;font-size:22px;line-height:1.2}
.tb{background:#fff;border-radius:16px;padding:18px 12px 8px;margin-bottom:20px}.tb h3{margin:0 12px 6px}table{width:100%;border-collapse:separate;border-spacing:0;table-layout:fixed}
th,td{padding:9px 12px;border-bottom:1px solid var(--line);text-align:right;font-weight:400;color:var(--mut)}thead th{font-size:14px;border-color:var(--ink)}tbody th{color:var(--ink);font-weight:500}tbody tr:last-child>*{border:0}
th:first-child{text-align:left;width:30%}tr>:nth-child(5),tr>:nth-child(6){text-align:left}td:nth-child(2){font-weight:700;font-size:18px;color:var(--ink)}
footer{padding:24px var(--pad) 48px;font-size:14px;color:var(--mut)}.note{background:var(--warnb);color:var(--warn);padding:12px var(--pad);font-weight:500}
.grow{flex:1 1 100%;padding-bottom:20px}.grow .num{font-size:34px;font-weight:700;line-height:1.15;margin:10px 0 12px}.grow .num small{font-size:16px;font-weight:400;color:var(--mut)}.grow .bar{background:var(--mutb)}.grow>p{margin:0 0 12px}
.gt{table-layout:auto}.gt th,.gt td{padding:10px 8px;text-align:right!important;white-space:nowrap}.gt tr>:first-child{text-align:left!important;padding-left:0;width:auto}.gt tr>:last-child{padding-right:0}.gt td{color:var(--mut);font-size:16px;font-weight:400}.gt td:nth-child(2){color:var(--ink);font-weight:700}.gt .sub th{font-weight:400;padding-left:16px}.gt .sub td:nth-child(2){font-weight:400}.gt .sum>*{border-top:1px solid var(--ink);font-weight:700;color:var(--ink)}
.grow ul{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:0 24px}.grow li{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:9px 0;border-top:1px solid var(--line);font-weight:500;line-height:1.3}.grow li small{display:block;font-weight:400;font-size:13px;color:var(--mut)}.next{padding-top:14px;border-top:1px solid var(--ink)}.note2{font-size:14px}.grow .note2{margin:12px 0 0}
.half{flex:1 1 440px;padding-bottom:20px}.half .num{font-size:34px;font-weight:700;line-height:1.15;margin:10px 0 12px}.half .num small{font-size:16px;font-weight:400;color:var(--mut)}.half .bar{background:var(--mutb)}.half .note2{margin:12px 0 0}.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:8px 40px}.two ul{display:block}.two h4{margin:8px 0;font-size:16px}.two strong{font-size:20px}
@media(max-width:640px){.half{flex-basis:100%}.gt tr>:nth-child(n){display:table-cell}.gt tr>:nth-child(3),.gt tr>:nth-child(4){display:none}.gt th,.gt td{padding:10px 5px;font-size:15px}.nc tr>:nth-child(n){display:table-cell!important}.nc thead th{white-space:normal;font-size:13px}.h3 tr>:nth-child(3),.h5 tr>:nth-child(5){display:none!important}.half .num small{display:block}.gt:not(.nc) th,.gt:not(.nc) td,.h5 th,.h5 td{padding:10px 3px;font-size:14px}.gt .chip{padding:3px 7px;font-size:12px}.h5 thead th{font-size:12px}.card{padding-left:16px;padding-right:16px}.tb{padding:16px 8px 6px}.tb h3{margin:0 5px 6px}table{table-layout:auto}th,td{padding:9px 5px}th:first-child{width:auto}tr>:nth-child(4),tr>:nth-child(5){display:none}td:nth-child(2),td:nth-child(3){white-space:nowrap}.chart .skip span{visibility:hidden}}
"""


def render(x: dict, note: str = "") -> str:
    D, now, was, pay, s, day = x["D"], x["now"], x["was"], x["pay"], x["sat"], x["day"]
    month, f = span(x["first"], D), x["forecast"]
    prev = span(x["pa"], x["pb"])
    val = lambda m, k="now": s[m][k]["v"] if s[m][k] else None
    per = lambda m: short(s[m]["now"]["a"], s[m]["now"]["b"]) if s[m]["now"] else "немає даних"
    lng = lambda m: span(s[m]["now"]["a"], s[m]["now"]["b"]) if s[m]["now"] else "немає даних"
    g = {"ig": grade(pay["ig"]["v"], 3, 2.5), "fb": grade(pay["fb"]["v"], 3, 2.5), "site": grade(pay["site"]["v"], 1.5, 1.5),
         "repeat90": grade(val("repeat90"), .20, .17), "reply15": grade(val("reply15"), .95, .90),
         "ttn_next_day": grade(val("ttn_next_day"), .70, .60), "refusal": grade(val("refusal"), .015, .02, False),
         "conv_ig": grade(val("conv_ig"), .13, .10), "conv_fb": grade(val("conv_fb"), .055, .04)}
    dn, dw = val("direct_new"), val("direct_new", "was")
    g["direct_new"] = grade(dn, dw, .85 * dw) if dn is not None and dw else "wait"
    mp, mpw = ratio(now["m"], now["to"]), ratio(was["m"], was["to"])
    g["margin"] = grade(mp, mpw - .01, mpw - .05) if mp and mpw else "wait"
    sh, shw = ratio(now["ad"], now["m"]), ratio(was["ad"], was["m"])
    g["share"] = grade(sh, .34, .40, False)  # окупність 3 і 2,5
    names = {"ig": "реклама Instagram", "fb": "реклама Facebook", "site": "реклама сайту", "direct_new": "нові замовлення без реклами",
             "ttn_next_day": "швидкість відправки", "repeat90": "друга покупка", "margin": "маржа товару", "reply15": "швидкість відповіді"}
    bad = [n for k, n in names.items() if g[k] == "bad"][:3]
    verdict = ("Вниз тягнуть: " + ", ".join(bad) + ".") if bad else "Показників нижче мінімуму немає."
    net_prev = f"{NOM[x['prev_end'].month - 1]}: {money(x['net_prev'])}" if x["net_prev"] else ""
    if f is None:
        h1, bar = f"Місяць щойно почався, ціль {money(x['goal'])} прибутку", f'<p class="row"><span>Прогноз буде з 5-го дня</span><span>{net_prev}</span></p>'
    else:
        p = max(0, min(100, 100 * f / x["goal"]))
        h1 = (f"Місяць іде на {money(f)} прибутку замість {x['goal'] // 1000}" if f < x["goal"] else f"Місяць іде на {money(f)} прибутку, ціль {x['goal'] // 1000} виконуємо")
        bar = f'<div><div class="bar"><i style="width:{p:.0f}%"></i></div><p class="row"><span>{100 * f / x["goal"]:.0f}% від цілі</span><span>{net_prev}</span></p></div>'
    mx = max(v["to"] for _, v in x["chart"])
    chart = "".join(f'<div class="{"last" if d == D else ""}{" skip" if len(x["chart"]) > 18 and d.day % 2 != D.day % 2 else ""}" title="{dm(d)}: оборот {full(v["to"])}, реклама {full(v["ad"])}, замовлень {v["n"]:.0f}">'
                    f'<b style="height:{190 * v["to"] / mx:.0f}px"><u style="height:{190 * min(v["ad"], v["to"]) / mx:.0f}px"></u></b><span>{d.day}</span></div>' for d, v in x["chart"])
    avg_to, avg_n, dp = now["to"] / now["days"], now["n"] / now["days"], ratio(day["m"], day["ad"])
    big = "".join(f"<div><strong>{v}</strong><div>{l}</div>{chip(st, t)}</div>" for v, l, st, t in (
        (full(day["to"]), "оборот", grade(day["to"], avg_to, .85 * avg_to), f"середнє {money(avg_to)}"),
        (f"{day['n']:.0f}", f"замовлень, з них {day['rep']:.0f} повторних", grade(day["n"], avg_n, .85 * avg_n), f"середнє {avg_n:.0f}"),
        (dec(dp), "окупність реклами", grade(dp, 3, 2.5), "ціль 3"),
        (full(x["for_debt"]), "можна на борг", "ok" if x["for_debt"] else "bad", f"борг {money(x['debt']['total'])}")))
    acts = "".join(f"<li><div><strong>{e(a)}</strong><span class=mut>{e(b)}</span></div><p>{e(c)}</p></li>" for _, a, b, c in actions(x)) or "<li><div><strong>Усі показники в нормі</strong></div></li>"
    good = [t for k, t in (("reply15", f"Відповідь до 15 хв: {pct(val('reply15'))}"), ("ig", f"Instagram: окупність {dec(pay['ig']['v'])}"), ("fb", f"Facebook: окупність {dec(pay['fb']['v'])}"),
                           ("site", f"Сайт: окупність {dec(pay['site']['v'])}"), ("refusal", f"Відмови на пошті: {pct(val('refusal'))}"), ("repeat90", f"Друга покупка: {pct(val('repeat90'))}"),
                           ("ttn_next_day", f"ТТН до наступного дня: {pct(val('ttn_next_day'))}"), ("conv_ig", f"Конверсія Instagram: {pct(val('conv_ig'))}"), ("conv_fb", f"Конверсія Facebook: {pct(val('conv_fb'))}")) if g[k] == "ok"]
    kv = lambda l, sm, v, st, t=None: f"<div class=kv><div>{l}<small>{sm}</small></div><div><strong>{v}</strong>{chip(st, t)}</div></div>"
    card = lambda h, p_, *r: f'<section class="card"><h3>{h}</h3><p class="mut">{p_}</p>{"".join(r)}</section>'
    debt_d = "{2}.{1}".format(*x["debt"]["date"].split("-"))
    free, freew = (now["m"] - now["ad"]) / now["days"], ratio(was["m"] - was["ad"], was["days"])
    cards = card("Нові клієнтки", "Чи окупається реклама",
                 kv("Instagram", "окупність, мінімум 2,5, ціль 3", dec(pay["ig"]["v"]), g["ig"]), kv("Facebook", "окупність, мінімум 2,5, ціль 3", dec(pay["fb"]["v"]), g["fb"]),
                 kv("Сайт", "окупність, мінімум 1,5", dec(pay["site"]["v"]), g["site"]),
                 kv("Нові замовлення без реклами", f"на день, двома тижнями раніше {dec(dw, 1)}", dec(dn, 1), g["direct_new"])) \
        + card("Клієнтки повертаються", "Чи задоволені вони",
               kv("Друга покупка за 90 днів", f"перша {lng('repeat90')}, ціль 20%", pct(val("repeat90")), g["repeat90"]), kv("Відповідь до 15 хвилин", "ціль 95%", pct(val("reply15")), g["reply15"]),
               kv("ТТН до наступного дня", f"{lng('ttn_next_day')}, ціль 70%", pct(val("ttn_next_day")), g["ttn_next_day"]), kv("Відмови на пошті", "не більше 1,5%", pct(val("refusal")), g["refusal"])) \
        + card("Витрати й борг", "Чи лишаються гроші",
               kv("Маржа товару", f"{prev} {pct(mpw)}", pct(mp), g["margin"]), kv("Реклама від маржі", f"{prev} {pct(shw)}", pct(sh), g["share"]),
               kv("Борг за кредитами", f"на {debt_d}", money(x["debt"]["total"]), "warn"),
               kv("Можна на борг сьогодні", "середнє вільних грошей за 7 днів", full(x["for_debt"]), "ok" if x["for_debt"] else "bad"))
    cur, v_, w_ = short(x["first"], D), (lambda m: pct(val(m))), (lambda m: pct(val(m, "was")))
    table = lambda h, rows: (f'<section class="tb"><h3>{h}</h3><table><thead><tr>' + "".join(f'<th scope="col">{c}</th>' for c in ("Показник", "Зараз", "Ціль", "Було", "Період", "Стан")) + "</tr></thead><tbody>"
                             + "".join(f'<tr><th scope="row">{r[0]}</th>' + "".join(f"<td>{c}</td>" for c in r[1:5]) + f"<td>{chip(r[5])}</td></tr>" for r in rows) + "</tbody></table></section>")
    tables = table("Реклама й продажі", [
        ("Оборот", money(now["to"]), "вище", money(was["to"]), cur, grade(now["to"], was["to"], .9 * was["to"]) if was["to"] else "wait"),
        ("Окупність Instagram", dec(pay["ig"]["v"]), "3", dec(pay["ig"]["was"]), cur, g["ig"]), ("Окупність Facebook", dec(pay["fb"]["v"]), "3", dec(pay["fb"]["was"]), cur, g["fb"]),
        ("Окупність сайту", dec(pay["site"]["v"]), "1,5", dec(pay["site"]["was"]), cur, g["site"]), ("Нові без реклами, на день", dec(dn, 1), "вище", dec(dw, 1), per("direct_new"), g["direct_new"]),
        ("Конверсія Instagram", v_("conv_ig"), "13%", w_("conv_ig"), per("conv_ig"), g["conv_ig"]), ("Конверсія Facebook", v_("conv_fb"), "5,5%", w_("conv_fb"), per("conv_fb"), g["conv_fb"])]) \
        + table("Клієнтки", [
            ("Друга покупка за 90 днів", v_("repeat90"), "20%", w_("repeat90"), per("repeat90"), g["repeat90"]), ("Відповідь до 15 хвилин", v_("reply15"), "95%", w_("reply15"), per("reply15"), g["reply15"]),
            ("ТТН до наступного дня", v_("ttn_next_day"), "70%", w_("ttn_next_day"), per("ttn_next_day"), g["ttn_next_day"]), ("Відмови на пошті", v_("refusal"), "до 1,5%", w_("refusal"), per("refusal"), g["refusal"])]) \
        + table("Гроші", [
            ("Маржа товару", pct(mp), "вище", pct(mpw), cur, g["margin"]), ("Маржа мінус реклама, на день", full(free), "вище", full(freew) if freew else "немає", cur, grade(free, freew, .9 * freew) if freew else "wait"),
            ("Борг за кредитами", money(x["debt"]["total"]), "0 ₴", "немає", debt_d, "warn")])
    warn = note or (f"Ранковий звіт ще не зроблено: показано дані за {dm(D)}." if x["late"] else "")
    return f"""<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow"><meta name="theme-color" content="#cbdcc9">
<title>SKIN.ONE: {dm(D)}</title><link rel="preconnect" href="https://fonts.googleapis.com"><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Onest:wght@400;500;600;700&display=swap"><style>{CSS}{CHART_CSS}</style></head><body><div class="wrap">
{f'<p class="note">{e(warn)}</p>' if warn else ''}
<div class="top"><section class="left"><p>Дані за {dm(D)}</p><h1>{h1}</h1><p style="font-size:18px">{verdict}</p>{bar}
<dl><div><dt>Оборот, {month}</dt><dd>{money(now['to'])}</dd></div><div><dt>Маржа</dt><dd>{money(now['m'])}</dd></div><div><dt>Реклама</dt><dd>{money(now['ad'])}</dd></div><div><dt>Друга покупка за 90 днів</dt><dd>{pct(val('repeat90'))}, ціль 20%</dd></div></dl>
<div style="margin-top:auto"><strong>Оборот по днях, найбільше {money(mx)}</strong><div class="chart" role="img" aria-label="Оборот і реклама по днях">{chart}</div><p style="font-size:14px;margin-top:8px">Світліше зелене – витрати на рекламу</p></div></section>
<main class="right"><section><h3>За {dm(D)}</h3><div class="big">{big}</div></section><section><h3>Що зробити сьогодні</h3><ol>{acts}</ol></section>
{'<section><h3>Усе добре</h3><div class="chips">' + ''.join(chip('ok', t) for t in good) + '</div></section>' if good else ''}</main></div>
<section class="sec"><div class="row"><h2>Важелі росту</h2><p class="mut">Більше локомотивів і бюджету за доброї окупності = більший оборот</p></div><div class="cards">{growth(x)}</div></section>
<section class="sec"><div class="row"><h2>Постійні клієнтки</h2><p class="mut">Чи повертаються вони і чи вигідно залучати нових</p></div><div class="cards">{regulars(x["regulars"])}{loyal(x)}</div></section>
<section class="sec"><div class="row"><h2>Що впливає на прибуток</h2><p class="mut">{month}</p></div><div class="cards">{cards}</div></section>
<section class="sec"><div class="row"><h2>Усі показники</h2><p class="mut">«Було» для грошей і реклами – {prev}, для клієнток – попередній такий самий період</p></div>{tables}</section>
<footer>Прибуток – прогноз за темпом місяця мінус середні витрати з P&amp;L. Точна цифра буде після закриття місяця.</footer></div></body></html>"""
