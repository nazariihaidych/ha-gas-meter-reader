"""Tests for the built-in local reader."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from custom_components.gas_meter_reader.local_reader import LocalReader, digit_labels, ncc

from .meter_images import COUNTER, SERIAL, meter_photo, region

CAL = {
    "rotation": 0,
    "regions": {"reading": region(COUNTER), "meter_id": region(SERIAL, pad=10)},
    "integer_digits": 5,
    "decimal_digits": 3,
}


def _trained(tmp_path: Path) -> LocalReader:
    reader = LocalReader(tmp_path)
    reader.set_reference(meter_photo("01234567"), CAL, "SN48217735")
    assert reader.learn(meter_photo("01234567"), 1234.567, 5, 3) == 8
    assert reader.learn(meter_photo("89012345", dx=12, dy=-8), 89012.345, 5, 3) > 0
    return reader


def test_digit_labels() -> None:
    assert digit_labels(1234.567, 5, 3) == [0, 1, 2, 3, 4, 5, 6, 7]
    assert digit_labels(7.1, 5, 3) == [0, 0, 0, 0, 7, 1, 0, 0]
    with pytest.raises(ValueError):
        digit_labels(123456.0, 5, 3)


def test_ncc_finds_template() -> None:
    rng = np.random.default_rng(1)
    img = rng.random((120, 160)) * 255
    scores = ncc(img, img[40:70, 50:90])
    assert np.unravel_index(scores.argmax(), scores.shape) == (40, 50)
    assert scores.max() == pytest.approx(1.0, abs=1e-6)


def test_needs_reference_and_samples(tmp_path: Path) -> None:
    reader = LocalReader(tmp_path)
    assert reader.read(meter_photo("01234567"), 5, 3, "X").errors
    reader.set_reference(meter_photo("01234567"), CAL, "SN48217735")
    res = reader.read(meter_photo("01234567"), 5, 3, "SN48217735")
    assert res.value is None
    assert "No digits learned" in res.errors[0]


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {},
        {"dx": 40, "dy": 25},
        {"dx": -30, "dy": 15, "scale": 1.08},
        {"scale": 0.9, "angle": 2.5},
        {"dx": 20, "angle": -4, "brightness": -40},
    ],
)
def test_reads_moved_photo(tmp_path: Path, kwargs: dict) -> None:
    reader = _trained(tmp_path)
    res = reader.read(meter_photo("56789012", **kwargs), 5, 3, "SN48217735")
    assert res.alignment_score > 0.6, res
    assert res.raw == "56789012", res
    assert res.value == pytest.approx(56789.012)
    assert res.confident, res.errors
    assert not res.meter_changed


def test_unseen_digits_are_never_confident(tmp_path: Path) -> None:
    reader = LocalReader(tmp_path)
    reader.set_reference(meter_photo("01234567"), CAL, "SN48217735")
    reader.learn(meter_photo("01234567"), 1234.567, 5, 3)
    res = reader.read(meter_photo("01234567", dx=5), 5, 3, "SN48217735")
    assert res.raw == "01234567"
    assert not res.confident
    assert any("8, 9" in e for e in res.errors)


def test_detects_replaced_meter(tmp_path: Path) -> None:
    reader = _trained(tmp_path)
    same = reader.read(meter_photo("01234570", dx=10), 5, 3, "SN48217735")
    other = reader.read(meter_photo("00000123", serial="No 99 0613 2", dx=10), 5, 3, "SN48217735")
    assert not same.meter_changed and same.meter_score > 0.8
    assert other.meter_changed, other.meter_score
    # After the new meter is confirmed its serial becomes the reference.
    assert reader.set_meter_reference(meter_photo("00000123", serial="No 99 0613 2"), "NO9906132")
    again = reader.read(meter_photo("00000150", serial="No 99 0613 2", dy=6), 5, 3, "NO9906132")
    assert not again.meter_changed


def test_state_survives_reload(tmp_path: Path) -> None:
    _trained(tmp_path)
    reader = LocalReader(tmp_path)
    reader.load()
    assert reader.reference is not None
    assert all(reader.model.counts().values())
    res = reader.read(meter_photo("56789012", dx=15), 5, 3, "SN48217735")
    assert res.raw == "56789012"


def test_forget(tmp_path: Path) -> None:
    reader = _trained(tmp_path)
    reader.forget_digits()
    assert sum(reader.model.counts().values()) == 0
    assert not (tmp_path / "digits.npz").exists()


def test_counter_near_photo_edge(tmp_path: Path) -> None:
    """Meter filling the photo: the counter's surroundings are partly outside it."""
    reader = _trained(tmp_path)
    res = reader.read(meter_photo("56789012", dx=-270, dy=-20), 5, 3, "SN48217735")
    assert res.alignment_score > 0.8, res
    assert res.raw == "56789012"


def test_typo_in_confirmed_value_is_not_learned(tmp_path: Path) -> None:
    """A confirmed value with a wrong digit must not teach that digit."""
    reader = LocalReader(tmp_path)
    reader.set_reference(meter_photo("01234567"), CAL, "SN48217735")
    reader.learn(meter_photo("01234567"), 1234.567, 5, 3)
    # Typo: the photo shows ...567 but 8 was typed for the last drum.
    reader.learn(meter_photo("01234567", dx=6), 1234.568, 5, 3)
    assert reader.model.counts()[8] == 0
    # Typed value unrelated to the photo: nothing learned at all.
    before = sum(reader.model.counts().values())
    assert reader.learn(meter_photo("01234567", dx=-6), 9999.999, 5, 3) == 0
    assert sum(reader.model.counts().values()) == before


def test_reads_with_levelled_reference(tmp_path: Path) -> None:
    """Calibration photo tilted 6°: straightened, then tilted shots still read."""
    from custom_components.gas_meter_reader import photo as ph

    ref_photo = meter_photo("01234567", angle=6)
    tilt = ph.estimate_tilt(ref_photo)
    # Regions as drawn on the straightened photo.
    cal = {**CAL, "tilt": tilt, "regions": {
        k: _levelled_region(v, ref_photo, tilt)
        for k, v in CAL["regions"].items()
    }}
    reader = LocalReader(tmp_path)
    reader.set_reference(ref_photo, cal, "SN48217735")
    reader.learn(ref_photo, 1234.567, 5, 3)
    reader.learn(meter_photo("89012345", angle=5, dx=10), 89012.345, 5, 3)
    res = reader.read(meter_photo("56789012", angle=8, dx=-20), 5, 3, "SN48217735")
    assert res.raw == "56789012", res
    assert res.confident, res.errors


def _levelled_region(region: dict, photo, tilt: float) -> dict:
    """Where a base-canvas region lands once the photo (canvas rotated by -tilt) is levelled.

    meter_photo rotates the canvas about its centre without growing it; levelling
    rotates it back with expand=True, which only adds a border around it.
    """
    from custom_components.gas_meter_reader import photo as ph

    w, h = photo.size
    lw, lh = ph.level(photo, tilt).size
    ox, oy = (lw - w) / 2, (lh - h) / 2
    return {
        "x": (region["x"] * w + ox) / lw,
        "y": (region["y"] * h + oy) / lh,
        "w": region["w"] * w / lw,
        "h": region["h"] * h / lh,
    }


def test_box_fit_flags_boxes_off_the_drums(tmp_path: Path) -> None:
    photo = meter_photo("01234567")
    good = LocalReader(tmp_path / "good")
    good.set_reference(photo, CAL, "SN48217735")
    assert good.stats()["box_fit_ok"], good.stats()

    reading = dict(CAL["regions"]["reading"])
    reading["x"] += 0.33 * reading["w"] / 8  # a third of a drum to the right
    bad = LocalReader(tmp_path / "bad")
    bad.set_reference(photo, {**CAL, "regions": {**CAL["regions"], "reading": reading}}, "SN48217735")
    assert not bad.stats()["box_fit_ok"], bad.stats()

    wrong_count = LocalReader(tmp_path / "count")
    wrong_count.set_reference(photo, {**CAL, "integer_digits": 6}, "SN48217735")
    assert not wrong_count.stats()["box_fit_ok"], wrong_count.stats()


def test_learn_reports_conflict(tmp_path: Path) -> None:
    reader = LocalReader(tmp_path)
    reader.set_reference(meter_photo("01234567"), CAL, "SN48217735")
    reader.learn(meter_photo("01234567"), 1234.567, 5, 3)
    assert reader.last_learn == "learned"
    # Confirmed value contradicts what is clearly on the photo.
    assert reader.learn(meter_photo("01234567", dx=5), 9876.543, 5, 3) == 0
    assert reader.last_learn == "conflict"


@pytest.mark.parametrize("scale", [0.45, 0.6, 1.5])
def test_reads_much_closer_or_further(tmp_path: Path, scale: float) -> None:
    """Photos taken from a very different distance than the calibration photo."""
    reader = LocalReader(tmp_path)
    reader.set_reference(meter_photo("01234567"), CAL, "SN48217735")
    reader.learn(meter_photo("01234567"), 1234.567, 5, 3)
    reader.learn(meter_photo("89012345", dx=10), 89012.345, 5, 3)
    res = reader.read(meter_photo("56789012", scale=scale), 5, 3, "SN48217735")
    assert res.alignment_score >= 0.8, res
    assert res.raw == "56789012", res


def test_correction_replaces_a_wrongly_learned_digit(tmp_path: Path) -> None:
    """A misread saved automatically is learned under the wrong digit; correcting it fixes that."""
    reader = LocalReader(tmp_path)
    reader.set_reference(meter_photo("01234567"), CAL, "SN48217735")
    reader.learn(meter_photo("01234567"), 1234.567, 5, 3)
    reader.learn(meter_photo("89012345", dx=10), 89012.345, 5, 3)
    photo = meter_photo("56789012", dx=-8)
    # As if the reader had read the last drum (a 2) as 7 and the reading was saved.
    align = reader.align(photo)
    reader.model.add(reader._cells(align, 8)[7], 7)
    reader.model.add(reader._cells(reader.align(meter_photo("56789012", dx=4)), 8)[7], 7)
    assert reader.read(photo, 5, 3, "SN48217735").raw == "56789017"

    reader.learn(photo, 56789.012, 5, 3, corrected=[7])
    assert reader.read(photo, 5, 3, "SN48217735").raw == "56789012"
    assert reader.read(meter_photo("56789012", dx=6), 5, 3, "SN48217735").raw == "56789012"
    # A plain confirmation (nothing corrected) still keeps the typo guard.
    before = reader.model.counts()
    reader.learn(meter_photo("56789012"), 56789.013, 5, 3)
    assert reader.model.counts()[3] == before[3]
