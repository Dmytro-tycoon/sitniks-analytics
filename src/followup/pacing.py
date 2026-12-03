"""Людський темп масових розсилок (правило власника 03.12.2026).

Масові розсилки клієнткам (дожим, «Як вам догляд?», будь-які майбутні) НЕ надсилаються
одночасно — між повідомленнями різним клієнткам випадкова пауза, як у людини.
Межі в секундах: env MASS_SEND_MIN_SEC / MASS_SEND_MAX_SEC (за замовчуванням 20–60).
Не стосується агента «Ціна?» — це відповідь на щойно отримане повідомлення.
"""
import asyncio
import os
import random


def bounds() -> tuple:
    try:
        lo = float(os.getenv("MASS_SEND_MIN_SEC", "20"))
        hi = float(os.getenv("MASS_SEND_MAX_SEC", "60"))
    except ValueError:
        lo, hi = 20.0, 60.0
    lo = max(3.0, lo)
    return lo, max(lo, hi)


async def human_pause():
    lo, hi = bounds()
    await asyncio.sleep(random.uniform(lo, hi))
