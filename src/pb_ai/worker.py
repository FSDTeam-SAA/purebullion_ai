"""Celery app + beat schedule. Scheduled briefings create DRAFTS only (admin approves)."""

from celery import Celery
from celery.schedules import crontab

from pb_ai.config import get_settings

settings = get_settings()

celery_app = Celery("pb_ai", broker=settings.redis_url, include=["pb_ai.content.tasks"])
celery_app.conf.update(
    timezone=settings.market_timezone,
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
)

if settings.briefing_schedule_enabled:
    celery_app.conf.beat_schedule = {
        "morning-snapshot": {
            "task": "pb_ai.generate_briefing",
            "schedule": crontab(hour=8, minute=30, day_of_week="mon-fri"),
            "args": ("morning_snapshot",),
        },
        "daily-briefing": {
            "task": "pb_ai.generate_briefing",
            "schedule": crontab(hour=16, minute=30, day_of_week="mon-fri"),
            "args": ("daily_briefing",),
        },
        "weekly-wrap": {
            "task": "pb_ai.generate_briefing",
            "schedule": crontab(hour=17, minute=0, day_of_week="fri"),
            "args": ("weekly_wrap",),
        },
        "week-ahead": {
            "task": "pb_ai.generate_briefing",
            "schedule": crontab(hour=17, minute=0, day_of_week="sun"),
            "args": ("week_ahead",),
        },
    }
