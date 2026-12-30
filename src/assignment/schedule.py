"""Графік змін з Google-таблиці «Робочий графік» (власник 30.12.2026: бот бере зміни звідси).

Вкладка = місяць («Січень»), у A1 — рік; рядок «Дата | День | <менеджерки> | На зміні», у клітинці ім'я або «вихідний».
Таблицю перечитуємо раз на CACHE_SEC. Кожне вдале читання копіюємо в Supabase chat_shifts; якщо таблиця недоступна,
у клітинці помилка або вкладки місяця ще немає — працюємо за цією копією, а про помилку кажемо власнику.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from datetime import date
from urllib.parse import quote

SHEET_ID = os.getenv("SHIFTS_SHEET_ID") or "1Xoxahv6jSsdf9beHeQQf7lbgJP-Er10CqaZrjmqktnc"
MONTHS = ("Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень", "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень")
OFF = {"", "вихідний", "вихідна", "-", "–", "—"}
CACHE_SEC = 120
WARN_AFTER = 3      # стільки читань поспіль з помилкою (≈6 хв) — тоді попереджаємо

_cache: dict = {}   # (рік, місяць) → (час, {день: імена | текст помилки}, помилка читання)
_fails: dict = {}
_session = None


def parse(rows: list, year: int, month: int, known) -> dict:
    """Рядки вкладки → {день місяця: [імена на зміні] або текст помилки}. Кидає ValueError, якщо вкладка не читається."""
    got = re.search(r"20\d\d", str(rows[0][0]) if rows and rows[0] else "")
    if got and int(got.group()) != year:
        raise ValueError(f"у вкладці «{MONTHS[month - 1]}» графік на {got.group()} рік")
    h = next((i for i, r in enumerate(rows) if r and str(r[0]).strip() == "Дата"), None)
    if h is None:
        raise ValueError(f"у вкладці «{MONTHS[month - 1]}» немає рядка «Дата»")
    names = {i: str(v).strip() for i, v in enumerate(rows[h]) if i > 1 and str(v).strip() not in ("", "На зміні")}
    bad = [n for n in names.values() if n not in known]
    if bad or not names:
        raise ValueError(f"невідомі менеджерки в шапці: {', '.join(bad) or 'порожньо'}")
    out = {}
    for r in rows[h + 1:]:
        if not r or not str(r[0]).strip().isdigit():
            continue
        d, on, err = int(r[0]), [], None
        for i, n in names.items():
            v = (str(r[i]) if i < len(r) else "").strip()
            if v.casefold() == n.casefold():
                on.append(n)
            elif v.casefold() not in OFF:
                err = f"{d:02}.{month:02} у колонці «{n}» написано «{v[:30]}» — має бути «{n}» або «вихідний»"
        out[d] = err or on or f"на {d:02}.{month:02} нікого немає на зміні"
    return out


def _http():
    global _session
    if _session is None:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
        scopes, b64 = ["https://www.googleapis.com/auth/spreadsheets.readonly"], os.getenv("GOOGLE_SERVICE_ACCOUNT_B64", "")
        make = service_account.Credentials
        _session = AuthorizedSession(
            make.from_service_account_info(json.loads(base64.b64decode(b64)), scopes=scopes) if b64
            else make.from_service_account_file(os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "google-service-account.json"), scopes=scopes))
    return _session


def read_tab(title: str):
    """Рядки вкладки; None — такої вкладки немає."""
    base = f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET_ID}"
    r = _http().get(base, params={"fields": "sheets.properties.title"}, timeout=10)
    r.raise_for_status()
    tab = next((s["properties"]["title"] for s in r.json()["sheets"] if s["properties"]["title"].strip() == title), None)
    if tab is None:
        return None
    r = _http().get(base + "/values/" + quote(f"'{tab}'!A1:Z60", safe=""), timeout=10)
    r.raise_for_status()
    return r.json().get("values", [])


def month_shifts(year: int, month: int, known) -> tuple:
    """({день: імена | помилка}, помилка читання | None, чи свіже)."""
    hit = _cache.get((year, month))
    if hit and time.monotonic() - hit[0] < CACHE_SEC:
        return hit[1], hit[2], False
    try:
        rows = read_tab(MONTHS[month - 1])
        days, err = (parse(rows, year, month, known) if rows is not None else {}), None
    except ValueError as e:
        days, err = {}, str(e)
    except Exception as e:  # noqa: BLE001
        days, err = {}, f"таблиця не відкрилась ({type(e).__name__})"
    _cache[(year, month)] = (time.monotonic(), days, err)
    return days, err, True


def shift(day: date, known, load_copy, save_copy) -> tuple:
    """(імена на зміні, попередження | None). load_copy() → імена з копії; save_copy({дата: імена})."""
    days, err, fresh = month_shifts(day.year, day.month, known)
    got = days.get(day.day)
    if fresh:
        good = {date(day.year, day.month, d): v for d, v in days.items() if isinstance(v, list)}
        if good:
            try:
                save_copy(good)
            except Exception as e:  # noqa: BLE001 — копія лише запасна
                print(f"[chat_assign] копія графіка не збереглась: {e}", flush=True)
    if isinstance(got, list):
        _fails.pop(day, None)
        return got, None
    problem = got or err or (f"у вкладці немає дня {day:%d.%m}" if days else None)
    if not problem:                     # вкладки цього місяця ще немає
        return load_copy(), None
    _fails[day] = _fails.get(day, 0) + fresh
    return load_copy(), (problem if _fails[day] >= WARN_AFTER else None)
