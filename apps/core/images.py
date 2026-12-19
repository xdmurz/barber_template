"""Uploaded images: random file names, metadata stripped, size bounded.

Photos straight from a phone carry EXIF data (GPS position, device, time). Every
uploaded image is re-encoded to WebP without metadata before it is stored
(privacy by default), and files are removed when replaced or deleted: also by bulk
and cascade deletes (post_delete signal), and only once the transaction commits.
"""

import uuid
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.utils.deconstruct import deconstructible
from django.utils.translation import gettext_lazy as _
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_SIDE_PX = 2000
# Decoding cost grows with pixels, not bytes: a small PNG can expand to gigabytes.
MAX_PIXELS = 40_000_000


@deconstructible
class RandomName:
    """upload_to that hides the original file name (it may contain personal data)."""

    def __init__(self, folder: str) -> None:
        self.folder = folder

    def __call__(self, instance: models.Model, filename: str) -> str:
        return f"{self.folder}/{uuid.uuid4().hex}.webp"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, RandomName) and other.folder == self.folder

    def __hash__(self) -> int:
        return hash(self.folder)


def validate_image_size(file) -> None:
    if file.size > MAX_UPLOAD_BYTES:
        raise ValidationError(
            _("The image is too large (maximum %(mb)d MB)."),
            code="too_large",
            params={"mb": MAX_UPLOAD_BYTES // (1024 * 1024)},
        )
    _check_pixels(file)
    _check_decodes(file)


def _check_decodes(file) -> None:
    """Fully decode (at reduced size for JPEG) so truncated files fail as form errors."""
    file.seek(0)
    try:
        with Image.open(file) as img:
            img.draft("RGB", (MAX_SIDE_PX, MAX_SIDE_PX))
            img.load()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValidationError(_("Upload a valid image."), code="invalid_image") from exc
    finally:
        file.seek(0)


def _check_pixels(file) -> None:
    """Read only the header and reject images with too many pixels to decode safely."""
    file.seek(0)
    try:
        with Image.open(file) as img:
            width, height = img.size
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise ValidationError(_("Upload a valid image."), code="invalid_image") from exc
    finally:
        file.seek(0)
    if width * height > MAX_PIXELS:
        raise ValidationError(
            _("The image has too many pixels (maximum %(mp)d megapixels)."),
            code="too_many_pixels",
            params={"mp": MAX_PIXELS // 1_000_000},
        )


def sanitize_image(file) -> ContentFile:
    """Return the image re-encoded as WebP: upright, at most MAX_SIDE_PX, no metadata."""
    _check_pixels(file)
    with Image.open(file) as original:
        original.draft("RGB", (MAX_SIDE_PX, MAX_SIDE_PX))  # JPEG: decode at reduced size
        img = ImageOps.exif_transpose(original)
        img.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX))
        has_alpha = "A" in img.getbands() or "transparency" in img.info
        img = img.convert("RGBA" if has_alpha else "RGB")
        buffer = BytesIO()
        # No exif/icc/xmp arguments: Pillow writes none of the source metadata.
        img.save(buffer, "WEBP", quality=85)
    return ContentFile(buffer.getvalue())


def delete_file_on_commit(storage, name: str) -> None:
    """Delete a stored file once the current transaction commits (never on rollback)."""
    if name:
        transaction.on_commit(lambda: storage.delete(name))


class SanitizedImagesMixin(models.Model):
    """Sanitizes new uploads in ``sanitized_image_fields`` and cleans up old files."""

    sanitized_image_fields: tuple[str, ...] = ()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs) -> None:
        old_names: dict[str, str] = {}
        if self.pk and self.sanitized_image_fields:
            row = type(self).objects.filter(pk=self.pk).values(*self.sanitized_image_fields)
            old_names = row.first() or {}
        new_files = []
        for name in self.sanitized_image_fields:
            field_file = getattr(self, name)
            if field_file and not field_file._committed:
                field_file.save(f"{name}.webp", sanitize_image(field_file), save=False)
                new_files.append(field_file)
        try:
            super().save(*args, **kwargs)
        except Exception:
            for field_file in new_files:  # the row was not saved: don't leave orphans
                field_file.storage.delete(field_file.name)
            raise
        for name, old in old_names.items():
            if old and old != getattr(self, name).name:
                delete_file_on_commit(getattr(self, name).storage, old)


def delete_image_files(sender: type, instance: SanitizedImagesMixin, **kwargs) -> None:
    for name in instance.sanitized_image_fields:
        field_file = getattr(instance, name)
        if field_file:
            delete_file_on_commit(field_file.storage, field_file.name)


def connect_image_cleanup() -> None:
    """Connect file cleanup to every concrete model using the mixin (called in ready())."""
    from django.apps import apps

    for model in apps.get_models():
        if issubclass(model, SanitizedImagesMixin):
            post_delete.connect(
                delete_image_files, sender=model, dispatch_uid=f"image-cleanup-{model._meta.label}"
            )
