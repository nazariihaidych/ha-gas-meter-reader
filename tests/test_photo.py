"""Tests for photo naming, layout and image helpers."""

from __future__ import annotations

from datetime import datetime
import io
from pathlib import Path

from PIL import Image
import pytest

from custom_components.gas_meter_reader import photo as ph


def _jpeg(size=(400, 300), exif_time: str | None = None, orientation: int | None = None) -> bytes:
    img = Image.new("RGB", size, "white")
    exif = Image.Exif()
    if exif_time:
        exif.get_ifd(0x8769)[0x9003] = exif_time
    if orientation:
        exif[0x0112] = orientation
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def test_normalize_meter_id() -> None:
    assert ph.normalize_meter_id(" 12-34 ab ") == "1234AB"
    assert ph.normalize_meter_id(None) == ""


def test_layout_and_filename() -> None:
    when = datetime(2026, 3, 5, 7, 8, 9)
    assert ph.photo_relative_dir("0412/77", when) == Path("0412-77/2026/2026-03/2026-03-05")
    assert ph.photo_filename(when, "No 123 456") == "2026-03-05_07-08-09_NO123456.jpg"
    assert ph.photo_filename(when, "") == "2026-03-05_07-08-09_unknown.jpg"


def test_safe_component_blocks_traversal() -> None:
    assert ph.safe_component("../..") == "unknown"
    assert "/" not in ph.safe_component("a/../b")


def test_unique_path(tmp_path: Path) -> None:
    first = tmp_path / "a.jpg"
    assert ph.unique_path(first) == first
    first.write_bytes(b"x")
    assert ph.unique_path(first).name == "a_2.jpg"


def test_load_photo_reads_exif_time_and_orientation() -> None:
    loaded = ph.load_photo(_jpeg(exif_time="2026:01:02 03:04:05", orientation=6))
    assert loaded.exif_time == datetime(2026, 1, 2, 3, 4, 5)
    # Orientation 6 = rotated 90°: the upright image is portrait.
    assert loaded.image.size == (300, 400)


def test_load_photo_without_exif() -> None:
    loaded = ph.load_photo(_jpeg())
    assert loaded.exif_time is None


def test_rotate_and_crop() -> None:
    img = Image.new("RGB", (400, 200))
    assert ph.rotate(img, 90).size == (200, 400)
    assert ph.rotate(img, 360).size == (400, 200)
    crop = ph.crop_region(img, {"x": 0.25, "y": 0.5, "w": 0.5, "h": 0.25}, pad=0)
    assert crop.size == (200, 50)


def test_valid_region() -> None:
    assert ph.valid_region({"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5})
    assert not ph.valid_region({"x": 0.8, "y": 0.1, "w": 0.5, "h": 0.5})
    assert not ph.valid_region(None)
    assert not ph.valid_region({"x": 0.1})


def test_encode_jpeg_downscales() -> None:
    data = ph.encode_jpeg(Image.new("RGB", (4000, 3000)), max_side=1000)
    assert Image.open(io.BytesIO(data)).size == (1000, 750)


def test_level_and_map_region_follow_pil() -> None:
    """A region moved to another tilt stays on the same spot of the photo."""
    import numpy as np
    from PIL import ImageDraw

    img = Image.new("L", (800, 500), 0)
    ImageDraw.Draw(img).rectangle((560, 80, 640, 130), fill=255)
    region = {"x": 560 / 800, "y": 80 / 500, "w": 80 / 800, "h": 50 / 500}
    for tilt in (6.0, -9.5):
        moved = ph.map_region(region, img.size, 0.0, tilt)
        lv = np.asarray(ph.level(img, tilt))
        ys, xs = np.nonzero(lv > 128)
        h, w = lv.shape
        assert (moved["x"] + moved["w"] / 2) * w == pytest.approx(xs.mean(), abs=3)
        assert (moved["y"] + moved["h"] / 2) * h == pytest.approx(ys.mean(), abs=3)
        back = ph.map_region(moved, img.size, tilt, 0.0)
        assert back["x"] == pytest.approx(region["x"], abs=0.005)
        assert back["y"] == pytest.approx(region["y"], abs=0.005)


@pytest.mark.parametrize("angle", [4, -7, 11])
def test_estimate_tilt_levels_a_tilted_meter(angle: float) -> None:
    from .meter_images import COUNTER, meter_photo, region

    photo = meter_photo("01234567", angle=angle)
    assert ph.estimate_tilt(photo) == pytest.approx(-angle, abs=0.5)
    # Refining around a rough box drawn on the photo levelled at 0 works too.
    assert ph.estimate_tilt(photo, around=region(COUNTER, pad=20)) == pytest.approx(-angle, abs=0.5)


def test_upright_applies_rotation_then_tilt() -> None:
    img = Image.new("RGB", (400, 200))
    assert ph.upright(img, {"rotation": 90, "tilt": None}).size == (200, 400)
    assert ph.upright(img, {"rotation": 0, "tilt": 10}).size[0] > 400


def test_level_ignores_non_finite_tilt() -> None:
    img = Image.new("RGB", (100, 80))
    for bad in (float("nan"), float("inf")):
        assert ph.level(img, bad).size == (100, 80)
