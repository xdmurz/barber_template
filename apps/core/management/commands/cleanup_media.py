"""Delete uploaded images that no record points to any more.

Images are deleted when replaced or when their record is deleted, but a transaction that
rolls back after the file was written leaves the file behind. Only folders used by this
project's uploads (``RandomName``) are scanned, and only files older than ``--min-age``
hours, so uploads still in progress are never touched.
"""

from datetime import timedelta

from django.apps import apps
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db import models
from django.utils import timezone

from apps.core.images import RandomName


def upload_fields():
    for model in apps.get_models():
        for field in model._meta.get_fields():
            if isinstance(field, models.FileField) and isinstance(field.upload_to, RandomName):
                yield model, field


class Command(BaseCommand):
    help = "Delete orphaned uploaded images (left by rolled-back saves). Run daily from cron."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only list, delete nothing.")
        parser.add_argument("--min-age", type=int, default=24, help="Hours (default 24).")

    def handle(self, *args, dry_run=False, min_age=24, **options):
        folders, referenced = set(), set()
        for model, field in upload_fields():
            folders.add(field.upload_to.folder)
            names = model._default_manager.exclude(**{field.name: ""}).values_list(
                field.name, flat=True
            )
            referenced.update(n for n in names if n)
        cutoff = timezone.now() - timedelta(hours=min_age)
        orphans = []
        for folder in sorted(folders):
            try:
                _dirs, files = default_storage.listdir(folder)
            except FileNotFoundError:
                continue
            for filename in files:
                name = f"{folder}/{filename}"
                if name in referenced or filename.startswith("."):
                    continue
                if default_storage.get_modified_time(name) > cutoff:
                    continue
                orphans.append(name)
        for name in orphans:
            if not dry_run:
                default_storage.delete(name)
            self.stdout.write(("would delete " if dry_run else "deleted ") + name)
        self.stdout.write(f"orphaned files: {len(orphans)}")
