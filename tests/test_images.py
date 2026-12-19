"""Uploaded images are re-encoded without metadata, renamed and cleaned up."""

from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.catalog.models import Barber
from apps.core.images import MAX_PIXELS, MAX_SIDE_PX, MAX_UPLOAD_BYTES, validate_image_size
from apps.core.models import GalleryImage

from .conftest import make_image

pytestmark = pytest.mark.django_db


def gps_exif() -> bytes:
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x8825] = {1: "N", 2: (52.0, 13.0, 0.0)}  # GPSInfo
    return exif.tobytes()


def test_upload_is_reencoded_as_webp_without_exif():
    barber = Barber(display_name="Kuba")
    barber.photo = make_image(exif=gps_exif())
    barber.save()

    assert barber.photo.name.startswith("barbers/")
    assert barber.photo.name.endswith(".webp")
    assert "Kowalski" not in barber.photo.name  # original file name is not kept
    with barber.photo.storage.open(barber.photo.name) as stored, Image.open(stored) as img:
        assert img.format == "WEBP"
        assert not img.getexif()
        assert "exif" not in img.info


def test_large_upload_is_downscaled():
    barber = Barber(display_name="Kuba")
    barber.photo = make_image(size=(MAX_SIDE_PX * 2, 100))
    barber.save()
    with barber.photo.storage.open(barber.photo.name) as stored, Image.open(stored) as img:
        assert max(img.size) == MAX_SIDE_PX


def test_transparency_is_kept():
    barber = Barber(display_name="Logo")
    barber.photo = make_image("PNG", mode="RGBA")
    barber.save()
    with barber.photo.storage.open(barber.photo.name) as stored, Image.open(stored) as img:
        assert img.mode == "RGBA"


def test_replacing_and_deleting_remove_old_files(django_capture_on_commit_callbacks):
    barber = Barber(display_name="Kuba")
    barber.photo = make_image()
    barber.save()
    first = barber.photo.name
    storage = barber.photo.storage

    with django_capture_on_commit_callbacks(execute=True):
        barber.photo = make_image()
        barber.save()
    second = barber.photo.name
    assert second != first
    assert not storage.exists(first)

    with django_capture_on_commit_callbacks(execute=True):
        barber.display_name = "Jakub"
        barber.save()  # no new upload: file kept
    assert storage.exists(second)

    with django_capture_on_commit_callbacks(execute=True):
        barber.delete()
    assert not storage.exists(second)


def test_files_survive_until_commit(django_capture_on_commit_callbacks):
    barber = Barber(display_name="Kuba")
    barber.photo = make_image()
    barber.save()
    name, storage = barber.photo.name, barber.photo.storage
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        barber.delete()
    assert storage.exists(name)  # a rollback here would keep a valid row → file
    assert len(callbacks) == 1


def test_bulk_and_cascade_deletes_remove_files(django_capture_on_commit_callbacks):
    items = []
    for _ in range(2):
        item = GalleryImage(alt_pl="x")
        item.image = make_image()
        item.save()
        items.append(item)
    storage = items[0].image.storage
    with django_capture_on_commit_callbacks(execute=True):
        GalleryImage.objects.all().delete()  # what the admin "delete selected" action does
    assert not any(storage.exists(i.image.name) for i in items)


def test_too_many_pixels_rejected_without_decoding():
    buffer = BytesIO()
    Image.new("1", (MAX_PIXELS // 1000 + 1, 1000)).save(buffer, "PNG")  # tiny file, huge image
    huge = SimpleUploadedFile("huge.png", buffer.getvalue())
    assert huge.size < MAX_UPLOAD_BYTES
    with pytest.raises(ValidationError) as excinfo:
        validate_image_size(huge)
    assert excinfo.value.code == "too_many_pixels"


def test_truncated_jpeg_rejected_by_validator():
    data = make_image(size=(400, 300)).read()
    truncated = SimpleUploadedFile("cut.jpg", data[: len(data) // 2])
    with pytest.raises(ValidationError) as excinfo:
        validate_image_size(truncated)
    assert excinfo.value.code == "invalid_image"


def test_non_image_rejected():
    with pytest.raises(ValidationError):
        validate_image_size(SimpleUploadedFile("a.jpg", b"not an image"))


def test_size_validator():
    validate_image_size(make_image())
    big = SimpleUploadedFile("a.jpg", b"x" * (MAX_UPLOAD_BYTES + 1))
    with pytest.raises(ValidationError):
        validate_image_size(big)
