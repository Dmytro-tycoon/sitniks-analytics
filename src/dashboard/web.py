"""Доступ до дашборда: /dashboard у Telegram-боті → кнопка з підписаним посиланням (10 хв) → cookie на 30 днів.

Хто має доступ: DASHBOARD_USERS (Telegram id через кому), типово — особистий чат власника TELEGRAM_SHADOW_CHAT_ID.
DASHBOARD_MODE=off — вимкнути. Секретів у посиланні немає: підпис HMAC від ключа, похідного від токена бота.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import time
from typing import Optional

from aiohttp import web

from src.config import settings

COOKIE, LINK_TTL, COOKIE_TTL, FRESH = "skdash", 600, 30 * 86400, 1200
HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
           "X-Content-Type-Options": "nosniff",
           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; frame-ancestors 'none'; base-uri 'none'"}
_cache = {"at": 0.0, "data": None}
_lock = asyncio.Lock()


def users() -> set:
    raw = os.getenv("DASHBOARD_USERS") or str(settings.TELEGRAM_SHADOW_CHAT_ID or "")
    return {int(u) for u in raw.split(",") if u.strip().isdigit() and int(u)}


def sign(kind: str, uid: int, exp: int) -> str:
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        raise RuntimeError("немає TELEGRAM_BOT_TOKEN")
    key = hashlib.sha256(b"dashboard:" + token.encode()).digest()
    return hmac.new(key, f"{kind}:{uid}:{exp}".encode(), hashlib.sha256).hexdigest()


def make(kind: str, uid: int, ttl: int) -> str:
    exp = int(time.time()) + ttl
    return f"{uid}.{exp}.{sign(kind, uid, exp)}"


def check(kind: str, value: Optional[str]) -> Optional[int]:
    """Підпис, строк і чи людина ДОСІ в списку доступу."""
    try:
        uid, exp, mac = (value or "").split(".")
        uid, exp = int(uid), int(exp)
        if hmac.compare_digest(mac.encode(), sign(kind, uid, exp).encode()) and exp > time.time() and uid in users():
            return uid
    except (ValueError, RuntimeError):
        pass
    return None


def login_url(uid: int) -> str:
    base = os.getenv("DASHBOARD_URL") or "https://bot-production-71cc6.up.railway.app"
    return f"{base}/dashboard/login?t={make('link', uid, LINK_TTL)}"


async def login(request: web.Request) -> web.Response:
    uid = check("link", request.query.get("t"))
    if not uid:
        return denied()
    r = web.Response(status=302, headers={**HEADERS, "Location": "/dashboard"})
    r.set_cookie(COOKIE, make("cookie", uid, COOKIE_TTL), max_age=COOKIE_TTL, httponly=True, samesite="Lax", path="/dashboard",
                 secure=request.host.split(":")[0] not in ("localhost", "127.0.0.1"))
    return r


def denied() -> web.Response:
    return web.Response(status=403, headers=HEADERS, content_type="text/html", charset="utf-8",
                        text='<!doctype html><html lang="uk"><meta name="viewport" content="width=device-width"><title>Вхід</title><body style="font:18px/1.5 system-ui;background:#f5f7f2;color:#1b2a21;padding:40px">'
                             "Посилання недійсне або застаріло. Напишіть боту <b>/dashboard</b> і натисніть кнопку «Відкрити».")


async def show(request: web.Request) -> web.Response:
    if not check("cookie", request.cookies.get(COOKIE)):
        return denied()
    from src.dashboard.data import fetch
    from src.dashboard.page import render
    note = ""
    async with _lock:
        if _cache["data"] is None or time.time() - _cache["at"] > FRESH:
            try:
                _cache.update(data=await asyncio.to_thread(fetch), at=time.time())
            except Exception as ex:  # noqa
                print(f"[dashboard] {type(ex).__name__}: {str(ex)[:200]}", flush=True)
                note = "Не вдалося оновити цифри: показано попередні."
        data = _cache["data"]
    if data is None:
        return web.Response(status=503, text="Таблиці зараз недоступні. Спробуйте за кілька хвилин.", headers=HEADERS)
    return web.Response(text=render(data, note), content_type="text/html", charset="utf-8", headers=HEADERS)


def register(app: web.Application) -> None:
    if os.getenv("DASHBOARD_MODE", "on") == "off":
        return
    app.router.add_get("/dashboard", show)
    app.router.add_get("/dashboard/login", login)
