from __future__ import annotations

import threading
from typing import Any, Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app import agent, db
from app.config import get_settings

_job_lock = threading.Lock()
_scheduler: Optional[BackgroundScheduler] = None


def run_daily_job(
    trigger_type: str = "manual",
    prompt_version: Optional[str] = None,
    synthesize_opening: bool = True,
) -> dict[str, Any]:
    """
    اجرای جاب روزانه:
    - فقط شماره‌های با flag='eligible' که امروز با آن‌ها تماس گرفته نشده تماس می‌گیرد.
    - شماره‌های answered و opt-out را رد کرده و دلیل آن را لاگ می‌کند.
    """
    with _job_lock:
        rows = db.list_phone_numbers()
        today = db.today_str()
        eligible_found = 0
        calls_started = 0
        skipped_rows: list[dict[str, Any]] = []
        call_ids: list[str] = []
        started_traces: list[dict[str, Any]] = []

        for row in rows:
            num = row["number"]
            flag = row["flag"]
            last_date = row.get("last_called_date")

            if flag != "eligible":
                skipped_rows.append({"number": num, "flag": flag, "reason": f"flag is {flag}"})
                continue

            if last_date == today:
                skipped_rows.append(
                    {"number": num, "flag": flag, "reason": f"already called today ({today})"}
                )
                continue

            eligible_found += 1
            trace = agent.start_call(
                number=num,
                trigger_source="daily_job",
                prompt_version=prompt_version,
                eval_mode=False,
                synthesize_opening=synthesize_opening,
            )
            call_ids.append(trace["call_id"])
            started_traces.append(trace)
            if trace["status"] == "active":
                calls_started += 1

        run_record = db.record_scheduler_run(
            trigger_type=trigger_type,
            eligible_found=eligible_found,
            calls_started=calls_started,
            skipped_rows=skipped_rows,
            call_ids=call_ids,
        )
        return {
            "scheduler_run": run_record,
            "started_calls": started_traces,
        }


def start_background_scheduler() -> None:
    global _scheduler
    settings = get_settings()
    if not settings.auto_run_daily_in_background:
        return
    if _scheduler is not None:
        return

    tz = ZoneInfo(settings.timezone)
    _scheduler = BackgroundScheduler(timezone=tz)
    _scheduler.add_job(
        lambda: run_daily_job(trigger_type="cron"),
        trigger=CronTrigger(hour=settings.daily_job_hour, minute=settings.daily_job_minute, timezone=tz),
        id="daily_car_preference_calls",
        replace_existing=True,
    )
    _scheduler.start()


def stop_background_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
