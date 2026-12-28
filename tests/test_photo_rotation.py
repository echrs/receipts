import io
import shutil
import time

import httpx
import pytest
from PIL import ExifTags, Image, ImageDraw, ImageFont, ImageOps

from .helpers import ROOT, gemini_reply, jpeg, read_draft, real_server, scan


def receipt_with_top_bar(paper="white", ink="black"):
    width, height = 600, 800
    img = Image.new("RGB", (width, height), paper)
    draw = ImageDraw.Draw(img)
    for y in range(70, height - 60, 30):
        draw.text((20, y), "MLIJEKO 2,8% 1L   1,29 EUR", fill=ink, font=ImageFont.load_default(size=22))
    draw.rectangle((0, 0, width, 50), fill=ink)
    return img


def blank_with_black_box(size, box):
    img = Image.new("RGB", size, "white")
    img.paste((0, 0, 0), box)
    return img


def dark_corners(img):
    x, y = img.width // 20, img.height // 40
    corners = {"top left": (x, y), "top right": (-x, y), "bottom left": (x, -y), "bottom right": (-x, -y)}
    return {name for name, (cx, cy) in corners.items() if sum(img.getpixel((cx % img.width, cy % img.height))) < 200}


@pytest.fixture
def saved_photo(client):
    def upload(photo):
        name = read_draft(client, photo)["photo"]
        return Image.open(io.BytesIO(client.get(f"/photos/{name}").content))

    return upload


def test_big_photo_is_shrunk(saved_photo):
    photo = saved_photo(jpeg(Image.new("RGB", (3000, 1200), "white")))
    assert (photo.format, photo.size) == ("JPEG", (640, 1600))


def test_landscape_is_turned_clockwise(saved_photo):
    photo = saved_photo(jpeg(blank_with_black_box((400, 200), (0, 0, 100, 50))))
    assert photo.size == (200, 400)
    assert dark_corners(photo) == {"top right"}


def test_portrait_that_could_be_either_way_up_is_left_alone(saved_photo):
    photo = saved_photo(jpeg(blank_with_black_box((200, 400), (0, 0, 50, 50))))
    assert photo.size == (200, 400)
    assert dark_corners(photo) == {"top left"}


def test_camera_rotation_tag_is_applied_first(saved_photo):
    exif = Image.Exif()
    turn_anticlockwise_to_view = 8
    exif[ExifTags.Base.Orientation] = turn_anticlockwise_to_view
    sideways = blank_with_black_box((200, 400), (0, 0, 50, 50)).transpose(Image.Transpose.ROTATE_270)
    photo = saved_photo(jpeg(sideways, exif=exif))
    assert photo.size == (200, 400)
    assert dark_corners(photo) == {"top left"}


@pytest.mark.parametrize("held", [0, 180], ids=["upright", "upside down"])
@pytest.mark.parametrize("paper, ink", [
    pytest.param("white", "black", id="clear print"),
    pytest.param("#2d2d2d", "#141414", id="dark photo"),
    pytest.param("white", "#aaaaaa", id="faded print"),
])
def test_receipt_ends_up_upright(client, gemini, held, paper, ink):
    gemini.answers(gemini_reply())
    name = read_draft(client, jpeg(receipt_with_top_bar(paper, ink).rotate(held)))["photo"]
    saved = client.get(f"/photos/{name}").content
    full_contrast = ImageOps.autocontrast(Image.open(io.BytesIO(saved)), cutoff=1)
    assert dark_corners(full_contrast) == {"top left", "top right"}
    assert gemini.requests[0].photos == [saved]


def test_very_long_photo_does_not_stall_the_scan(client):
    too_slow_seconds = 10
    started = time.perf_counter()
    read_draft(client, jpeg(Image.new("RGB", (100, 20000), "white")))
    assert time.perf_counter() - started < too_slow_seconds


def test_file_that_is_not_a_photo_is_refused(client, photo_files):
    response = scan(client, b"definitely not an image")
    assert response.status_code == 400
    assert "Couldn't read that image" in response.json()["detail"]
    assert client.get("/api/pending/count").json()["count"] == 0
    assert photo_files() == set()


def missing(model):
    model.unlink()


def loads_but_fails_on_every_photo(model):
    onnx_size_224, onnx_size_225 = b"\x08\xe0\x01", b"\x08\xe1\x01"
    head, _, tail = model.read_bytes().rpartition(onnx_size_224)
    model.write_bytes(head + onnx_size_225 + tail)


@pytest.mark.parametrize("damage, warning, times", [
    (missing, "Upside-down check is off", 1),
    (loads_but_fails_on_every_photo, "Upside-down check skipped", 2),
])
def test_scans_still_work_when_the_orientation_model_is_broken(tmp_path, damage, warning, times):
    for part in ("app", "static"):
        shutil.copytree(ROOT / part, tmp_path / part, ignore=shutil.ignore_patterns("__pycache__"))
    [model] = (tmp_path / "app").rglob("*.onnx")
    damage(model)
    with real_server(tmp_path / "log", tmp_path, RECEIPTS_DATA_DIR=str(tmp_path), RECEIPTS_FAKE_EXTRACT="1") as url:
        with httpx.Client(base_url=url, timeout=30) as client:
            names = [read_draft(client, jpeg(receipt_with_top_bar().rotate(180)))["photo"] for _ in range(2)]
    for name in names:
        assert dark_corners(Image.open(tmp_path / "photos" / name)) == {"bottom left", "bottom right"}
    assert (tmp_path / "log").read_text().count(warning) == times
