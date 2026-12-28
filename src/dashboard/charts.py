"""Графіки «Повторні покупки й постійні клієнтки» (власник 28.12.2026: усі три варіанти). Чистий SVG без скриптів:
сторінка забороняє JS (CSP), тому підказка — CSS :hover / :focus, а для телефона малюємо окремий вужчий графік."""
from __future__ import annotations

import calendar
from math import ceil

NOM = ("Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень", "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень")
INK, BACK, LOST, DEEP = "#1f7a4d", "#5fb083", "#c0445f", ("#8ab89a", "#4f8a67", "#1f4d36")
CSS = """
.big2{display:flex;flex-wrap:wrap;gap:14px 40px;margin:14px 0 20px}.big2 strong{display:block;font-size:34px;line-height:1.1;font-variant-numeric:normal}.big2 span{color:var(--mut);font-size:15px}
.rc h4{margin:14px 0 0;font-size:17px}.rc svg{display:block;width:100%;height:auto;overflow:visible;margin-top:6px}.rc svg.ph{display:none}.rc text{font:12px Onest,system-ui,sans-serif;fill:var(--mut)}.rc text.v{fill:var(--ink);font-weight:700;font-size:13px}.rc text.y{font-weight:700}
.rc .m{outline:none}.rc .m>rect{fill:transparent}.rc .m:hover>rect,.rc .m:focus>rect{fill:#1b2a2112}.rc .m g{display:none;pointer-events:none}.rc .m:hover g,.rc .m:focus g{display:block}.rc .m g rect{fill:var(--ink)}.rc .m g text{fill:#fff;font-size:13px}.rc .m g text.h{font-weight:700}
.lg{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:14px;color:var(--mut);margin-top:4px}.lg i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px}.lg i.dot{border-radius:50%}
.rc details{margin:8px 0 6px}.rc summary{cursor:pointer;font-weight:600;padding:6px 0}.rc .sc{overflow-x:auto}.rc .sc table{table-layout:auto}.rc .sc tr>:nth-child(n){display:table-cell;text-align:right;white-space:nowrap;font-size:14px;width:auto;padding:7px 10px}.rc .sc tr>:first-child{text-align:left;padding-left:0}.rc .sc td:nth-child(2){font-size:14px}
@media(max-width:640px){.rc svg.pc{display:none}.rc svg.ph{display:block}}
"""


def num(n) -> str:
    return f"{n:,}".replace(",", " ")


def sign(n) -> str:
    return f"+{num(n)}" if n > 0 else f"−{num(-n)}" if n < 0 else "0"


def net(r) -> int:
    return r["first"] + r["back"] - r["lost"]


def name(r) -> str:
    return f"{NOM[int(r['m'][5:]) - 1]} {r['m'][:4]}"


def bar(x, w, y0, y1, d, color, op, last) -> str:
    """Стовпчик від y0 до y1; заокруглений лише зовнішній кінець."""
    r = min(4, w / 2, abs(y1 - y0)) if last else 0
    return (f'<path d="M{x:.1f},{y0:.1f}V{y1 + d * r:.1f}q0,{-d * r:.1f} {r:.1f},{-d * r:.1f}h{w - 2 * r:.1f}q{r:.1f},0 {r:.1f},{d * r:.1f}V{y0:.1f}Z" '
            f'fill="{color}"{op}/>')


def svg(rows, partial, W, H, step, up, tip, title, down=(), dot=None) -> str:
    """up / down — [(значення(рядок), колір)] від осі назовні; partial — останній місяць ще триває (блідіший)."""
    cls, N, L, T = ("ph" if W < 500 else "pc"), len(rows), 40, 20
    bw = (W - L - 8) / N
    w = min(22, max(4, bw - (6 if bw > 14 else 3)))
    tot = lambda ser, r: sum(f(r) for f, _ in ser)
    top = max(1, ceil(max(tot(up, r) for r in rows) / step)) * step
    bot = ceil(max(tot(down, r) for r in rows) / step) * step if down else 0
    y = lambda v: T + H * (top - v) / (top + bot)
    out, hits = [], []
    for v in range(-bot, top + 1, step):
        out.append(f'<line x1="{L}" x2="{W - 8}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{"#e3e8e0" if v else "#1b2a21"}"/>'
                   f'<text x="{L - 8}" y="{y(v) + 4:.1f}" text-anchor="end">{num(abs(v))}</text>')
    full = rows[:-1] if partial and N > 1 else rows
    peak = max(range(len(full)), key=lambda i: tot(up, full[i]))
    every = 1 if bw > 27 else 2 if bw > 17 else 3
    for i, r in enumerate(rows):
        c = L + bw * (i + .5)
        op = ' opacity=".55"' if partial and i == N - 1 else ""
        for ser, d in ((up, 1), (down, -1)):
            ser, acc = [(f(r), col) for f, col in ser if f(r) > 0], 0
            for j, (v, col) in enumerate(ser):
                a, b = y(d * acc) - (2 * d if j else 0), y(d * (acc + v))
                if (a - b) * d < 1:
                    b = a - d
                out.append(bar(c - w / 2, w, a, b, d, col, op, j == len(ser) - 1))
                acc += v
        if dot:
            out.append(f'<circle cx="{c:.1f}" cy="{y(dot(r)):.1f}" r="{4.5 if bw > 17 else 3.5}" fill="#1b2a21" stroke="#fff" stroke-width="{2 if bw > 17 else 1.5}"/>')
        if not down and (i == peak or (i == N - 1 and bw > 27 and i - peak > 1)):
            out.append(f'<text class="v" text-anchor="middle" x="{c:.1f}" y="{y(tot(up, r)) - 6:.1f}">{num(tot(up, r))}</text>')
        if (N - 1 - i) % every == 0:
            out.append(f'<text text-anchor="middle" x="{c:.1f}" y="{T + H + 17}">{NOM[int(r["m"][5:]) - 1][:3].lower()}</text>')
        if i == 0 or r["m"].endswith("-01"):
            out.append(f'<text class="y" x="{L + bw * i:.1f}" y="{T + H + 33}">{r["m"][:4]}</text>')
        lines = [name(r) + (f" (по {partial})" if op else "")] + tip(r)
        tw = max(map(len, lines)) * 7.4 + 24
        tx = max(0, min(W - tw, c - tw / 2))
        text = "".join(f'<text{" class=h" if k == 0 else ""} x="{tx + 12:.1f}" y="{T + 22 + 18 * k}">{t}</text>' for k, t in enumerate(lines))
        hits.append(f'<g class="m" tabindex="0" role="img" aria-label="{", ".join(lines)}"><rect x="{L + bw * i:.1f}" y="{T}" width="{bw:.1f}" height="{H}"/>'
                    f'<g><rect x="{tx:.1f}" y="{T + 4}" width="{tw:.1f}" height="{18 * len(lines) + 12}" rx="8"/>{text}</g></g>')
    return f'<svg class="{cls}" viewBox="0 0 {W} {T + H + 38}" role="group" aria-label="{title}">{"".join(out)}{"".join(hits)}</svg>'


def chart(title, rows, partial, H, step, up, tip, legend=(), **kw) -> str:
    lg = "".join(f'<span><i{" class=dot" if t == "приріст" else ""} style="background:{c}"></i>{t}</span>' for c, t in legend)
    return (f"<h4>{title}</h4>" + (f'<div class="lg">{lg}</div>' if lg else "")
            + "".join(svg(rows, partial, W, H, step, up, tip, title, **kw) for W in (1240, 340)))


def regulars(x) -> str:
    """Три картки: скільки повторних покупок і постійних → прийшли / відпали → наскільки вони постійні."""
    if not x or len(x["months"]) < 2:
        return ""
    R, D = x["months"], x["day"]
    done = D.day == calendar.monthrange(D.year, D.month)[1]
    partial = "" if done else f"{D:%d.%m}"
    P = R[-1] if done else R[-2]
    mon, ago = name(P).split()[0].lower(), next((r for r in R if r["m"] == f"{int(P['m'][:4]) - 1}{P['m'][4:]}"), None)
    year = lambda k: f", рік тому {num(ago[k])}" if ago else ""
    big = lambda *a: '<div class="big2">' + "".join(f"<div><strong>{v}</strong><span>{t}</span></div>" for v, t in a) + "</div>"
    card = lambda h, p, body: f'<section class="card grow rc"><h3>{h}</h3><p class="mut">{p}</p>{body}</section>'
    lost_share = f'{100 * P["lost"] / R[R.index(P) - 1]["reg"]:.0f}%' if R.index(P) and R[R.index(P) - 1]["reg"] else "немає"
    a = card("Повторні покупки й постійні клієнтки", "Постійна – купила щонайменше двічі, остання покупка не більше 90 днів тому",
             big((num(P["rep"]), f"повторних покупок, {mon}{year('rep')}"), (num(P["reg"]), f"постійних клієнток на кінець місяця{year('reg')}"))
             + chart("Повторні покупки за місяць", R, partial, 170, 200, [(lambda r: r["rep"], INK)], lambda r: [f"Повторних покупок: {num(r['rep'])}"])
             + chart("Постійні клієнтки на кінець місяця", R, partial, 170, 400, [(lambda r: r["reg"], INK)],
                     lambda r: [f"Постійних: {num(r['reg'])}", f"За місяць: {sign(net(r))}"]))
    b = card("Прийшли і відпали", "Чому кількість постійних росте або стоїть",
             big((f"+{num(P['first'] + P['back'])}", f"прийшло й повернулось, {mon}"), (f"−{num(P['lost'])}", f"відпало, це {lost_share} постійних"), (sign(net(P)), "приріст за місяць"))
             + chart("Рух за місяць", R, partial, 230, 100, [(lambda r: r["first"], INK), (lambda r: r["back"], BACK)],
                     lambda r: [f"Стали постійними: {r['first']}", f"Повернулись: {r['back']}", f"Відпали: {r['lost']}", f"Приріст: {sign(net(r))}"],
                     ((INK, "стали постійними (друга покупка)"), (BACK, "повернулись після 90 днів тиші"), (LOST, "відпали"), ("#1b2a21", "приріст")),
                     down=[(lambda r: r["lost"], LOST)], dot=net)
             + '<p class="mut note2">Відпала – 90 днів без нової покупки. Чорна крапка вище нуля – база росте, нижче – меншає.</p>')
    g, s = ("2 покупки", "3–4 покупки", "5 і більше"), ("друга", "третя – четверта", "п’ята і далі")
    deep = lambda k: [(lambda r, i=i: r[k][i], DEEP[i]) for i in (2, 1, 0)]
    share = lambda r: f'{100 * r["g"][2] / r["reg"]:.0f}%' if r["reg"] else "немає"
    c = card("Наскільки вони постійні", "Чи стають клієнтки з часом вірнішими",
             big((num(P["g"][2]), "клієнток мають 5 і більше покупок"), (share(P), f"від усіх постійних{', рік тому ' + share(ago) if ago else ''}"))
             + chart("Постійні клієнтки за кількістю покупок", R, partial, 200, 400, deep("g"), lambda r: [f"{g[i]}: {r['g'][i]}" for i in (2, 1, 0)] + [f"Разом: {num(r['reg'])}"],
                     [(DEEP[i], g[i]) for i in (2, 1, 0)])
             + chart("Повторні покупки: яка вона за рахунком", R, partial, 170, 200, deep("s"), lambda r: [f"{s[i]}: {r['s'][i]}" for i in (2, 1, 0)] + [f"Разом: {num(r['rep'])}"],
                     [(DEEP[i], s[i]) for i in (2, 1, 0)])
             + '<details><summary>Усі цифри по місяцях</summary><div class="sc"><table><thead><tr>'
             + "".join(f'<th scope="col">{h}</th>' for h in ("Місяць", "Повторних покупок", "Стали постійними", "Повернулись", "Відпали", "Приріст", "Постійних", *g)) + "</tr></thead><tbody>"
             + "".join(f'<tr><th scope="row">{name(r)}{f" (по {partial})" if partial and r is R[-1] else ""}</th>'
                       + "".join(f"<td>{v}</td>" for v in (num(r["rep"]), r["first"], r["back"], r["lost"], sign(net(r)), num(r["reg"]), *r["g"])) + "</tr>" for r in reversed(R))
             + "</tbody></table></div></details>")
    return a + b + c
