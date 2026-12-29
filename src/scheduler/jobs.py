import os
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from datetime import datetime, timedelta
import pytz

from src.analyzer.pipeline import analyze_period
from src.telegram_bot.bot import send_daily_reports
from src.telegram_bot.ads_bot import send_daily_ads_report, reattribute_yesterday
from src.analyzer.stats_pipeline import run_stats_for_date
from src.sheets.client import SheetsClient
from src.sheets.ads_sums import write_daily_sums_to_sheet
from src.config import settings

KIEV_TZ = pytz.timezone("Europe/Kiev")


async def daily_analysis_job():
    """Щоранку: аналіз учорашнього дня + розсилка звітів"""
    print(f"[{datetime.now()}] daily_analysis_job started")
    now = datetime.now(KIEV_TZ)
    yesterday_start = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    try:
        await analyze_period(yesterday_start, today_start)
        await send_daily_reports(yesterday_start.date().isoformat())
        print(f"[{datetime.now()}] daily_analysis_job done")
    except Exception as e:
        print(f"[{datetime.now()}] daily_analysis_job FAILED: {e}")


async def daily_ads_sheet_job():
    """Щоранку о 08:45 Київ: пише суми по рекламних постах у Google Sheets."""
    print(f"[{datetime.now()}] daily_ads_sheet_job started")
    try:
        result = await write_daily_sums_to_sheet()
        print(f"[{datetime.now()}] daily_ads_sheet_job done: {result}")
    except Exception as e:
        print(f"[{datetime.now()}] daily_ads_sheet_job FAILED: {e}")


async def daily_hair_stats_job():
    """Щоранку о 05:30 Київ: збір статистики skin.one.hair → Google Sheets.

    Розраховує "вчорашній день" за Києвом (не за UTC),
    щоб уникнути плутанини при пуску близько до півночі.
    """
    from datetime import timedelta
    yesterday = (datetime.now(KIEV_TZ) - timedelta(days=1)).date()
    print(f"[{datetime.now()}] daily_hair_stats_job started for {yesterday}")
    try:
        sheets = SheetsClient(
            service_account_file=settings.GOOGLE_SERVICE_ACCOUNT_FILE,
            spreadsheet_id=settings.HAIR_STATS_SPREADSHEET_ID,
        )
        await run_stats_for_date(
            target_date=yesterday,
            fb_token=settings.FB_ACCESS_TOKEN,
            sheets=sheets,
        )
        print(f"[{datetime.now()}] daily_hair_stats_job done")
    except Exception as e:
        # run_stats_for_date уже шле Telegram-сповіщення про помилку
        print(f"[{datetime.now()}] daily_hair_stats_job FAILED: {e}")


async def scheduler_heartbeat():
    """Друкує серцебиття кожні 30 хвилин — щоб бачити чи планувальник живий."""
    print(f"[{datetime.now(KIEV_TZ).isoformat()}] scheduler heartbeat")


def setup_scheduler() -> AsyncIOScheduler:
    # job_defaults: якщо job не запустився вчасно (deploy/restart) —
    # apscheduler наздожене протягом 12 годин (misfire_grace_time=43200).
    # Це важливо, бо на Railway event loop інколи "провисає" на кілька годин
    # через паралельні Telegram polling-и, і job би пропускався зовсім.
    # coalesce=True: якщо пропущено кілька запусків — зробити лише один.
    job_defaults = {
        "misfire_grace_time": 12 * 60 * 60,
        "coalesce": True,
    }
    scheduler = AsyncIOScheduler(timezone=KIEV_TZ, job_defaults=job_defaults)
    # Щоденний аналіз переписок тимчасово призупинено (рішення користувача 14.10.2026).
    # Увімкнути: ENABLE_DAILY_ANALYSIS=1 у змінних Railway.
    if os.getenv("ENABLE_DAILY_ANALYSIS") == "1":
        scheduler.add_job(
            daily_analysis_job,
            CronTrigger(hour=5, minute=30, timezone=KIEV_TZ),
            id="daily_analysis",
            replace_existing=True,
        )
    # Звіт по рекламі — о 04:50 (з 17.12.2026; раніше 05:20, ще раніше 08:30)
    scheduler.add_job(
        send_daily_ads_report,
        CronTrigger(hour=4, minute=50, timezone=KIEV_TZ),
        id="daily_ads_report",
        replace_existing=True,
    )
    scheduler.add_job(
        reattribute_yesterday,
        CronTrigger(hour=22, minute=0, timezone=KIEV_TZ),
        id="daily_ads_reattribution",
        replace_existing=True,
    )
    # Статистика skin.one.hair вимкнена (рішення користувача 14.10.2026): таблицю волосся
    # не перезаписуємо. Увімкнути: ENABLE_HAIR_STATS=1 у змінних Railway.
    if os.getenv("ENABLE_HAIR_STATS") == "1":
        scheduler.add_job(
            daily_hair_stats_job,
            CronTrigger(hour=5, minute=30, timezone=KIEV_TZ),
            id="daily_hair_stats",
            replace_existing=True,
        )
    # Автодотиск «спитала ціну й замовкла» (A/B, з 27.11.2026). FOLLOWUP_MODE: off | shadow (default) | live.
    # 11:00 і 16:00 разом покривають усіх клієнток у вікні 3–22 год тиші.
    from src.followup.price_silent import followup_job, mode as followup_mode
    if followup_mode() != "off":
        scheduler.add_job(
            followup_job,
            CronTrigger(hour="11,16", minute=0, timezone=KIEV_TZ),
            id="followup_price_silent",
            replace_existing=True,
            misfire_grace_time=30 * 60,
        )
    # Агент «Ціна?» Facebook (з 01.12.2026): картки щодня 07:00, звіт власнику 15:00 і 23:05.
    from src.price_agent.agent import refresh_cards_job, report_job as price_agent_report, mode as price_agent_mode
    if price_agent_mode() != "off":
        scheduler.add_job(refresh_cards_job, CronTrigger(hour=7, minute=0, timezone=KIEV_TZ),
                          id="price_agent_cards", replace_existing=True, misfire_grace_time=60 * 60)
        scheduler.add_job(price_agent_report, CronTrigger(hour="15", minute=0, timezone=KIEV_TZ),
                          id="price_agent_report_15", replace_existing=True, misfire_grace_time=30 * 60)
        scheduler.add_job(price_agent_report, CronTrigger(hour="23", minute=5, timezone=KIEV_TZ),
                          id="price_agent_report_23", replace_existing=True, misfire_grace_time=30 * 60)
    # «Як вам догляд?» після отримання посилки (з 03.12.2026). AFTER_DELIVERY_MODE: off | shadow | live.
    # Ранковий слот 11:00–13:00 (наступного дня), вечірній 19:00–19:30 (якщо вікно IG закривається).
    from src.followup.after_delivery import after_delivery_job, after_delivery_watch_job, mode as ad_mode
    if ad_mode() != "off":
        scheduler.add_job(after_delivery_job, CronTrigger(hour="11,12", minute="0,30", timezone=KIEV_TZ),
                          id="after_delivery_morning", replace_existing=True, misfire_grace_time=20 * 60)
        scheduler.add_job(after_delivery_job, CronTrigger(hour="19", minute="0,20", timezone=KIEV_TZ),
                          id="after_delivery_evening", replace_existing=True, misfire_grace_time=8 * 60)
        scheduler.add_job(after_delivery_watch_job, CronTrigger(hour="8-22", minute="*/15", timezone=KIEV_TZ),
                          id="after_delivery_watch", replace_existing=True, misfire_grace_time=10 * 60)
    # «Ваше замовлення відправлено ✅ + ТТН» (з 07.12.2026): щойно НП прийняла посилку. SHIPPED_MODE: off | shadow | live.
    from src.followup.shipped import shipped_job, mode as shipped_mode
    if shipped_mode() != "off":
        scheduler.add_job(shipped_job, CronTrigger(hour="14-21", minute="5,35", timezone=KIEV_TZ),  # власник 10.12: з 14:00 (раніше відправок немає)
                          id="shipped_notice", replace_existing=True, misfire_grace_time=20 * 60)
    # Дотиск «замовкла посеред розмови» (з 08.12.2026, A/B). SILENT_MID_MODE: off | shadow (default) | live.
    from src.followup.silent_mid import silent_mid_job, mode as silent_mid_mode
    if silent_mid_mode() != "off":
        scheduler.add_job(silent_mid_job, CronTrigger(hour="11,17", minute=15, timezone=KIEV_TZ),
                          id="silent_mid", replace_existing=True, misfire_grace_time=30 * 60)
    # Розподіл нових чатів за графіком змін (з 29.12.2026): звіт дня власнику. CHAT_ASSIGN_MODE: off | shadow | live.
    from src.assignment.shifts import mode as chat_assign_mode, report_job as chat_assign_report
    if chat_assign_mode() != "off":
        scheduler.add_job(chat_assign_report, CronTrigger(hour=23, minute=2, timezone=KIEV_TZ),
                          id="chat_assign_report", replace_existing=True, misfire_grace_time=50 * 60)
    # Автозалишок ТОП-50 у «Закуп товару» (з 12.12.2026). STOCK_AUTO_MODE=off — вимкнути.
    if os.getenv("STOCK_AUTO_MODE", "on") != "off":
        from src.purchasing.stock_auto import run as stock_auto_run
        scheduler.add_job(stock_auto_run, CronTrigger(hour=4, minute=40, timezone=KIEV_TZ),
                          id="stock_auto", replace_existing=True)
    # Задоволеність клієнток для дашборда (з 17.12.2026), ~15 хв + пропущені ночі. SATISFACTION_MODE=off — вимкнути.
    if os.getenv("SATISFACTION_MODE", "on") != "off":
        from src.satisfaction.daily import nightly as satisfaction_run
        scheduler.add_job(satisfaction_run, CronTrigger(hour=3, minute=0, timezone=KIEV_TZ),
                          id="satisfaction_daily", replace_existing=True)
    # daily_ads_sheet_job більше НЕ окремим cron — write_daily_sums_to_sheet
    # тепер викликається інлайн наприкінці send_daily_ads_report (04:50),
    # щоб уникнути конкуренції за Sitniks API rate-limit.
    # Heartbeat: пише в лог кожні 30 хв — щоб бачити чи планувальник живий
    from apscheduler.triggers.interval import IntervalTrigger
    scheduler.add_job(
        scheduler_heartbeat,
        IntervalTrigger(minutes=30),
        id="heartbeat",
        replace_existing=True,
    )
    return scheduler
