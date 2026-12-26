"""Pure helpers for photo naming, storage layout and image processing.

Nothing here touches Home Assistant, so it can be unit tested on its own.
All functions that read or write files are blocking: call them from an executor.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import io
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
