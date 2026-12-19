"""Daily check of the backup container's work (it runs after the night's backup).

The backup container writes the time of its last good backup to ``.last-success`` and of
its last failed one to ``.last-failure`` in ``BACKUP_DIR``. An error is logged, which
reaches ``ERROR_EMAILS``, when the last run failed, or when there is no good backup from
the last ``BACKUP_MAX_AGE_HOURS``.
"""

import logging
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


def _read_time(path: Path) -> int | None:
    """The time in the marker file, None if there is none; PermissionError and bad
    contents are errors (the check would otherwise be silent)."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    return int(text.strip())


class Command(BaseCommand):
    help = "Report an error if the last backup failed or there is no recent good one."

    def handle(self, *args, **options):
        if not settings.BACKUP_DIR:
            self.stdout.write("BACKUP_DIR not set: skipped")
            return
        folder = Path(settings.BACKUP_DIR)
        try:
            success = _read_time(folder / ".last-success")
            failure = _read_time(folder / ".last-failure")
        except (OSError, ValueError) as exc:
            logger.error("Backup check: cannot read the markers in %s: %s", folder, exc)
            return
        now = time.time()
        if failure is not None and (success is None or failure > success):
            logger.error(
                "Backup check: the last backup failed %.0f hours ago (see the backup "
                "container's log)",
                (now - failure) / 3600,
            )
            return
        if success is None:
            logger.error("Backup check: no successful backup recorded in %s", folder)
            return
        age_hours = (now - success) / 3600
        if age_hours > settings.BACKUP_MAX_AGE_HOURS:
            logger.error("Backup check: last successful backup %.0f hours ago", age_hours)
        else:
            self.stdout.write(f"last successful backup {age_hours:.1f} hours ago")
