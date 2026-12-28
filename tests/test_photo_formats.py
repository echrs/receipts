import io

import pytest
from PIL import Image

from .helpers import pending_scans, scan


def photo_in(image_format, **options):
    out = io.BytesIO()
    Image.new("RGB", (100, 200), "white").save(out, format=image_format, **options)
    return out.getvalue()


def two_picture_phone_jpeg():
    return photo_in("MPO", save_all=True, append_images=[Image.new("RGB", (50, 100), "white")])


@pytest.mark.parametrize("photo", [
    photo_in("JPEG"), two_picture_phone_jpeg(), photo_in("PNG"), photo_in("WEBP"), photo_in("AVIF"),
], ids=["jpeg", "two-picture jpeg", "png", "webp", "avif"])
def test_photos_from_phones_and_screenshots_are_saved_as_jpeg(client, photo):
    response = scan(client, photo)
    assert response.status_code == 200, response.text
    saved = Image.open(io.BytesIO(client.get(f"/photos/{response.json()['draft']['photo']}").content))
    assert (saved.format, saved.size) == ("JPEG", (100, 200))


HEIC_HEADER = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\0" * 100
HEIC_HEADER_WITH_GENERIC_BRAND = b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00mif1heic" + b"\0" * 100


@pytest.mark.parametrize("photo", [
    photo_in("TIFF"), photo_in("GIF"), photo_in("BMP"), photo_in("PPM"), HEIC_HEADER, HEIC_HEADER_WITH_GENERIC_BRAND,
], ids=["tiff", "gif", "bmp", "ppm", "heic", "generic heic"])
def test_other_image_formats_get_a_clear_error(client, photo_files, photo):
    response = scan(client, photo)
    assert response.status_code == 400
    assert response.json()["detail"] == "Couldn't read that image. Try a JPEG or PNG photo."
    assert (pending_scans(client), photo_files()) == ([], set())
