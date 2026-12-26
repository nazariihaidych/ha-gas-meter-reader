"""Pure helpers for photo naming, storage layout and image processing.

Nothing here touches Home Assistant, so it can be unit tested on its own.
All functions that read or write files are blocking: call them from an executor.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import io
import math
from pathlib import Path
import re
from typing import Any

from PIL import Image, ImageOps

_EXIF_DATETIME_ORIGINAL = 0x9003  # DateTimeOriginal (in the Exif IFD)
_EXIF_DATETIME = 0x0132  # DateTime (in IFD0)
_EXIF_IFD = 0x8769

_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def normalize_meter_id(value: str | None) -> str:
    """Return a meter id in a comparable form: alphanumerics only, upper case."""
    if not value:
        return ""
    return re.sub(r"[^0-9A-Za-z]", "", str(value)).upper()


def safe_component(value: str, fallback: str = "unknown") -> str:
    """Make a string safe to use as one path component."""
    cleaned = _UNSAFE_CHARS.sub("-", str(value).strip()).strip(".-")
    return cleaned or fallback


def photo_relative_dir(house_id: str, taken_at: datetime) -> Path:
    """Folder of a photo below the storage root: <house>/YYYY/YYYY-MM/YYYY-MM-DD."""
    return (
        Path(safe_component(house_id))
        / taken_at.strftime("%Y")
        / taken_at.strftime("%Y-%m")
        / taken_at.strftime("%Y-%m-%d")
    )


def photo_filename(taken_at: datetime, meter_id: str | None, ext: str = ".jpg") -> str:
    """File name of a photo: YYYY-MM-DD_HH-MM-SS_<meter id>.jpg."""
    meter = safe_component(normalize_meter_id(meter_id) or "unknown")
    return f"{taken_at.strftime('%Y-%m-%d_%H-%M-%S')}_{meter}{ext}"


def unique_path(path: Path) -> Path:
    """Return path, or path with a _2, _3... suffix if it already exists."""
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


@dataclass(slots=True)
class LoadedPhoto:
    """A photo decoded, upright, with its capture time if the camera stored one."""

    image: Image.Image
    exif_time: datetime | None


def _parse_exif_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip().rstrip("\x00"), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def load_photo(data: bytes) -> LoadedPhoto:
    """Decode an image, rotate it upright using EXIF and read its capture time."""
    img = Image.open(io.BytesIO(data))
    img.load()
    exif_time: datetime | None = None
    try:
        exif = img.getexif()
        exif_time = _parse_exif_datetime(
            exif.get_ifd(_EXIF_IFD).get(_EXIF_DATETIME_ORIGINAL)
        ) or _parse_exif_datetime(exif.get(_EXIF_DATETIME))
    except Exception:  # noqa: BLE001 - broken EXIF must never block a reading
        exif_time = None
    upright = ImageOps.exif_transpose(img) or img
    if upright.mode not in ("RGB", "L"):
        upright = upright.convert("RGB")
    return LoadedPhoto(image=upright, exif_time=exif_time)


def rotate(img: Image.Image, degrees: int) -> Image.Image:
    """Rotate clockwise by 0, 90, 180 or 270 degrees."""
    degrees = int(degrees) % 360
    if degrees == 0:
        return img
    # PIL rotates counter-clockwise for positive angles.
    return img.rotate(-degrees, expand=True)


def valid_region(region: Any) -> bool:
    """Whether a region is a dict of fractions x, y, w, h inside the image."""
    if not isinstance(region, dict):
        return False
    try:
        x, y, w, h = (float(region[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return False
    return 0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1 and x + w <= 1.0001 and y + h <= 1.0001


def crop_region(img: Image.Image, region: dict[str, float], pad: float = 0.02) -> Image.Image:
    """Crop a region given as fractions of the image, with a small padding."""
    width, height = img.size
    x0 = max(0.0, float(region["x"]) - pad)
    y0 = max(0.0, float(region["y"]) - pad)
    x1 = min(1.0, float(region["x"]) + float(region["w"]) + pad)
    y1 = min(1.0, float(region["y"]) + float(region["h"]) + pad)
    return img.crop((round(x0 * width), round(y0 * height), round(x1 * width), round(y1 * height)))


def encode_jpeg(img: Image.Image, max_side: int | None = None, quality: int = 90) -> bytes:
    """Encode as JPEG, downscaling so the longer side is at most max_side."""
    if max_side and max(img.size) > max_side:
        img = img.copy()
        img.thumbnail((max_side, max_side))
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def write_bytes(path: Path, data: bytes) -> None:
    """Write a file, creating its folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


__all__ = [
    "LoadedPhoto",
    "crop_region",
    "encode_jpeg",
    "load_photo",
    "normalize_meter_id",
    "photo_filename",
    "photo_relative_dir",
    "rotate",
    "safe_component",
    "unique_path",
    "valid_region",
    "write_bytes",
]


# ------------------------------------------------------------------ levelling
# "tilt" is a small extra rotation, in degrees counter-clockwise, applied after
# the 90° rotation so that the counter runs level. Regions are fractions of the
# levelled image, so every reader and the calibration page must use level().


def _fill(img: Image.Image) -> Any:
    return img.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))


def level(img: Image.Image, tilt: float | None) -> Image.Image:
    """Rotate by tilt degrees (counter-clockwise), keeping the whole photo."""
    if not tilt or not math.isfinite(float(tilt)):
        return img
    return img.rotate(
        float(tilt), resample=Image.Resampling.BICUBIC, expand=True, fillcolor=_fill(img)
    )


def upright(img: Image.Image, calibration: dict[str, Any]) -> Image.Image:
    """The photo as calibration regions refer to it: 90° rotation, then tilt."""
    return level(rotate(img, int(calibration.get("rotation") or 0)), calibration.get("tilt"))


def _levelled_size(size: tuple[int, int], tilt: float) -> tuple[float, float]:
    w, h = size
    a = math.radians(tilt)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    return w * c + h * s, w * s + h * c


def _to_levelled(x: float, y: float, size: tuple[int, int], tilt: float) -> tuple[float, float]:
    """A point of the unlevelled photo -> the photo levelled by tilt."""
    w, h = size
    lw, lh = _levelled_size(size, tilt)
    a = math.radians(tilt)
    dx, dy = x - w / 2, y - h / 2
    # Counter-clockwise on screen, with y pointing down.
    return lw / 2 + dx * math.cos(a) + dy * math.sin(a), lh / 2 - dx * math.sin(a) + dy * math.cos(a)


def _from_levelled(x: float, y: float, size: tuple[int, int], tilt: float) -> tuple[float, float]:
    lw, lh = _levelled_size(size, tilt)
    w, h = size
    a = math.radians(tilt)
    dx, dy = x - lw / 2, y - lh / 2
    return w / 2 + dx * math.cos(a) - dy * math.sin(a), h / 2 + dx * math.sin(a) + dy * math.cos(a)


def map_region(
    region: dict[str, float] | None, size: tuple[int, int], from_tilt: float, to_tilt: float
) -> dict[str, float] | None:
    """Move a region drawn at one tilt to the same spot of the meter at another tilt.

    size is the photo after the 90° rotation, before any tilt. The region keeps
    its width and height; only its centre moves.
    """
    if not valid_region(region):
        return None
    assert region is not None
    fw, fh = _levelled_size(size, from_tilt)
    tw, th = _levelled_size(size, to_tilt)
    cx = (region["x"] + region["w"] / 2) * fw
    cy = (region["y"] + region["h"] / 2) * fh
    ox, oy = _from_levelled(cx, cy, size, from_tilt)
    nx, ny = _to_levelled(ox, oy, size, to_tilt)
    w, h = region["w"] * fw, region["h"] * fh
    x = min(max(nx - w / 2, 0.0), tw - w)
    y = min(max(ny - h / 2, 0.0), th - h)
    return {"x": x / tw, "y": y / th, "w": min(w / tw, 1.0), "h": min(h / th, 1.0)}


def estimate_tilt(
    img: Image.Image,
    rotation: int = 0,
    tilt: float = 0.0,
    around: dict[str, float] | None = None,
    max_angle: float = 15.0,
) -> float:
    """Tilt that makes the strongest horizontal edges level.

    The counter window has long horizontal top and bottom edges. With a region
    (drawn at the current tilt) only the area around it is used, so pipes or
    the meter body do not decide the angle.
    """
    import numpy as np  # noqa: PLC0415

    base = level(rotate(img, rotation), tilt).convert("L")
    if valid_region(around):
        assert around is not None
        bw, bh = base.size
        x, y, w, h = around["x"] * bw, around["y"] * bh, around["w"] * bw, around["h"] * bh
        base = base.crop(
            (
                max(0, int(x - w * 0.15)),
                max(0, int(y - h * 1.5)),
                min(bw, int(x + w * 1.15)),
                min(bh, int(y + h * 2.5)),
            )
        )
    scale = 800 / max(base.size)
    if scale < 1:
        base = base.resize((max(8, round(base.width * scale)), max(8, round(base.height * scale))))
    fill = int(np.asarray(base).mean())
    best, best_score = 0.0, -1.0
    for step, span in ((1.0, max_angle), (0.25, 1.0)):
        centre = best
        for angle in np.arange(centre - span, centre + span + 1e-6, step):
            rotated = np.asarray(
                base.rotate(float(angle), resample=Image.Resampling.BILINEAR, fillcolor=fill),
                dtype=np.float32,
            )
            h, w = rotated.shape
            inner = rotated[int(h * 0.1) : int(h * 0.9), int(w * 0.1) : int(w * 0.9)]
            edges = np.abs(np.diff(inner, axis=0))
            profile = edges.sum(axis=1)
            score = float((profile**2).sum() / max(1.0, float(profile.sum())) ** 2)
            if score > best_score:
                best, best_score = float(angle), score
    return round(tilt + best, 2)
