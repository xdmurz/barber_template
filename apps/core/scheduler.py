"""A small in-process scheduler for the periodic jobs (``manage.py run_scheduler``).

It replaces cron in the Docker setup: one ``scheduler`` container runs it. Every
``FREQUENT_MIN`` minutes it runs ``expire_holds`` and ``send_reminders``; once a day at
``SCHEDULER_DAILY_AT`` (local time) it runs ``apply_retention``, ``cleanup_media`` and
``check_backups``.
A failing job is logged (and emailed, see ``ERROR_EMAILS``) and does not stop the others.
All jobs are safe to run twice, so a restart or a second scheduler does no harm.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.core.management import call_command
from django.db import close_old_connections
from django.utils import timezone

logger = logging.getLogger(__name__)

FREQUENT_MIN = 5
FREQUENT = ("expire_holds", "send_reminders")
DAILY = ("apply_retention", "cleanup_media", "check_backups")


def daily_time() -> time:
    hours, minutes = settings.SCHEDULER_DAILY_AT.split(":")
    return time(int(hours), int(minutes))


@dataclass
class State:
    last_frequent: datetime | None = None
    last_daily: date | None = None
    started: datetime = field(default_factory=timezone.now)


def due(now: datetime, state: State) -> list[str]:
    """Jobs to run at ``now``; updates ``state``."""
    jobs: list[str] = []
    if state.last_frequent is None or now - state.last_frequent >= timedelta(minutes=FREQUENT_MIN):
        jobs += FREQUENT
        state.last_frequent = now
    local = timezone.localtime(now)
    if local.time() >= daily_time() and state.last_daily != local.date():
        # Not on the first day if started after the daily time: no surprise run at start-up.
        if state.last_daily is not None or timezone.localtime(state.started).time() < (
            daily_time()
        ):
            jobs += DAILY
        state.last_daily = local.date()
    return jobs


def run(jobs: list[str]) -> None:
    for job in jobs:
        close_old_connections()
        try:
            call_command(job)
        except Exception:
            logger.exception("Scheduled job %s failed", job)
    close_old_connections()
