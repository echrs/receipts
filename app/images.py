import io
import logging
import threading
from pathlib import Path
from typing import Any, NamedTuple

from PIL import Image, ImageOps

ACCEPTED_FORMATS = ("JPEG", "PNG", "WEBP", "AVIF")
MAX_EDGE = 1600
MIN_UPSIDE_DOWN_LEAD = 0.05
# From PaddleClas, as shipped by RapidAI. Apache-2.0, see app/models/NOTICE.
ORIENTATION_MODEL = Path(__file__).parent / "models" / "doc_orientation.onnx"
MAX_ORIENTATION_TILES = 16
MODEL_RESIZE = 256
MODEL_INPUT_SIZE = 224
IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD = [0.229, 0.224, 0.225]
QUARTER_TURN_CLOCKWISE = Image.Transpose.ROTATE_270

log = logging.getLogger(__name__)


class UnreadableImage(ValueError):
    pass


def prepare_image(data: bytes) -> bytes:
    try:
        img: Image.Image = Image.open(io.BytesIO(data), formats=ACCEPTED_FORMATS)
        img = ImageOps.exif_transpose(img)
    except Exception as e:
        raise UnreadableImage("Couldn't read that image. Try a JPEG or PNG photo.") from e
    if img.width > img.height:
        img = img.transpose(QUARTER_TURN_CLOCKWISE)
    img = img.convert("RGB")
    img.thumbnail((MAX_EDGE, MAX_EDGE))
    if is_upside_down(img):
        img = img.transpose(Image.Transpose.ROTATE_180)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85)
    return out.getvalue()


class OrientationModel(NamedTuple):
    session: Any
    upright_index: int
    upside_down_index: int


_orientation_lock = threading.Lock()
_orientation_model: OrientationModel | None = None
_orientation_failed = False


def _load_orientation_model() -> OrientationModel:
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.log_severity_level = 3
    options.intra_op_num_threads = 2
    session = onnxruntime.InferenceSession(
        str(ORIENTATION_MODEL), options, providers=["CPUExecutionProvider"]
    )
    labels = session.get_modelmeta().custom_metadata_map["character"].splitlines()
    return OrientationModel(session, labels.index("0"), labels.index("180"))


def _get_orientation_model() -> OrientationModel | None:
    global _orientation_model, _orientation_failed
    with _orientation_lock:
        if _orientation_model is None and not _orientation_failed:
            try:
                _orientation_model = _load_orientation_model()
            except Exception as e:
                _orientation_failed = True
                log.warning("Upside-down check is off: couldn't load the orientation model (%s)", e)
        return _orientation_model


def _orientation_input(np, tile: Image.Image):
    margin = (MODEL_RESIZE - MODEL_INPUT_SIZE) // 2
    centre = (margin, margin, margin + MODEL_INPUT_SIZE, margin + MODEL_INPUT_SIZE)
    tile = tile.resize((MODEL_RESIZE, MODEL_RESIZE), Image.Resampling.BILINEAR).crop(centre)
    pixels = np.asarray(tile, dtype=np.float32) / 255
    pixels = (pixels - IMAGENET_MEAN) / IMAGENET_STD
    return pixels.transpose(2, 0, 1).astype(np.float32)


def _tiles_with_legible_text(img: Image.Image) -> list[Image.Image]:
    half_width = max(1, min(img.size) // 2)
    step = max(1, half_width // 2)
    tiles = [
        img.crop((left, top, left + half_width, top + half_width))
        for top in range(0, img.height - half_width + 1, step)
        for left in range(0, img.width - half_width + 1, step)
    ]
    every_nth = max(1, len(tiles) // MAX_ORIENTATION_TILES)
    return tiles[::every_nth][:MAX_ORIENTATION_TILES]


def _upside_down_lead(model: OrientationModel, tiles: list[Image.Image]) -> float:
    import numpy as np

    batch = np.stack([_orientation_input(np, t) for t in tiles])
    input_name = model.session.get_inputs()[0].name
    average = model.session.run(None, {input_name: batch})[0].mean(axis=0)
    return float(average[model.upside_down_index]) - float(average[model.upright_index])


def is_upside_down(img: Image.Image) -> bool:
    model = _get_orientation_model()
    if model is None:
        return False
    try:
        return _upside_down_lead(model, _tiles_with_legible_text(img)) >= MIN_UPSIDE_DOWN_LEAD
    except Exception as e:
        log.warning("Upside-down check skipped: %s", e)
        return False
