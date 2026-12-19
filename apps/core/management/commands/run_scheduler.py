import signal
import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core import scheduler


class Command(BaseCommand):
    help = (
        "Run the periodic jobs forever (expire_holds and send_reminders every 5 minutes, "
        "apply_retention, cleanup_media and check_backups daily at SCHEDULER_DAILY_AT). "
        "Used by the "
        "scheduler container instead of cron."
    )

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run every job once and exit.")

    def handle(self, *args, once=False, **options):
        if once:
            scheduler.run(list(scheduler.FREQUENT + scheduler.DAILY))
            return
        stopping = False

        def stop(signum, frame):
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        state = scheduler.State()
        self.stdout.write(f"Scheduler started; daily jobs at {scheduler.daily_time():%H:%M}.")
        while not stopping:
            jobs = scheduler.due(timezone.now(), state)
            if jobs:
                scheduler.run(jobs)
            for _ in range(30):  # check twice a minute, stop within a second
                if stopping:
                    break
                time.sleep(1)
        self.stdout.write("Scheduler stopped.")
