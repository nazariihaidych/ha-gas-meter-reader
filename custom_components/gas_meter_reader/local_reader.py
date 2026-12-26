"""Built-in local reader: nothing leaves Home Assistant.

How it works:
1. Calibration stores a reference: the area around the counter in the
   calibration photo, and where the reading and meter id regions sit in it.
2. A new photo is aligned to that reference: template matching (normalised
   cross-correlation) over a few angles and scales finds the counter, so a
   handheld photo taken from a slightly different place still lines up.
3. The counter box is split into one cell per drum. Each cell is compared with
   digit images learned from earlier confirmed readings (nearest neighbour).
   A drum caught between two numbers is resolved from the drum to its right.
4. Every confirmed reading teaches it the digits on that photo.
5. The meter id is not read as text: its region is compared with the image of
   the current meter's serial number, and a clear difference flags a possible
   meter replacement.

Only numpy and Pillow are used; both ship with Home Assistant. Everything here
is blocking: call it from an executor.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from .photo import level, rotate, valid_region

WORK_SIDE = 1600  # longer side of the working image, px
COARSE = 4  # downscale factor of the first alignment pass
ANGLES = (-4.0, 0.0, 4.0)
# Size of the counter relative to the calibration photo: from about three
# times further away to 2.6 times closer, in steps of about 12%.
SCALES = tuple(float(s) for s in np.geomspace(0.33, 2.6, 19))
# Coarse hits at clearly different scales that are checked at full resolution.
CANDIDATES = 3
# Context kept around the counter for alignment, as part of its width and height.
# Small, because a meter that fills the photo leaves little room around the counter.
ANCHOR_MARGIN_X = 0.12
ANCHOR_MARGIN_Y = 0.5
# The photo is padded by this part of the template, so a counter near the edge
# (or its margin just outside the photo) can still be matched.
EDGE_PAD = 0.4
# Share of digit strokes in the middle 60% of each cell (median over cells). On
# real photos fitting boxes gave 0.84-1.0; boxes a third of a drum off, or the
# wrong digit count, gave 0.15-0.69.
FIT_MIN_CENTRED = 0.72
LEARN_AGREE_SCORE = 0.6
# A corrected drum removes samples of other digits this similar to it: a
# sample learned from the same photo under the wrong digit scores about 1.0,
# while different digits on the same meter stay below 0.8.
CORRECTION_FORGET = 0.93  # a known digit on a confirmed photo must match at least this
# A cell that matches another known digit this well is that digit: the typed value
# has a typo there, so the cell is not learned under the typed label.
LOOKS_LIKE_OTHER = 0.9
# For a digit not learned yet, only a near-identical match to another digit counts
# as a typo: a new digit must never be blocked from being learned.
LOOKS_IDENTICAL = 0.97
DIGIT_W, DIGIT_H = 28, 44
SLACK = 2  # px of shift tolerance when matching a digit (28x44 digit)
# Only the middle band of a drum is compared: the edges show parts of the next
# digits, which made 6 and 0 (or 5 and 6) look alike on real meters.
BAND_TOP, BAND_BOTTOM, BAND_INSET = 0.15, 0.85, 0.08
CELL_INSET = 0.06  # trimmed from each side of a drum cell
MAX_PER_LABEL = 40
NOVELTY = 0.97  # a sample this similar to a known one adds nothing

MIN_ALIGN_SCORE = 0.5  # below this the counter is "not found"; a mistake only means review
# Learning or keeping a calibration for a new meter needs a clear match: on real
# photos another meter model lined up at up to 0.71, the same meter at 0.91+.
SURE_ALIGN_SCORE = 0.8
DIGIT_MIN_SCORE = 0.70
DIGIT_MIN_MARGIN = 0.04
ROLL_MIN_SCORE = 0.55  # both halves of a turning drum must match at least this
ROLL_MAX_SCORE = 0.85  # a match this clean is a whole digit, not a turning drum
METER_MIN_SCORE = 0.7

_REFERENCE = "reference.npz"
_DIGITS = "digits.npz"


# --------------------------------------------------------------------- helpers


def to_work(image: Image.Image, rotation: int, tilt: float | None = None) -> Image.Image:
    """Upright and levelled, grayscale, longer side WORK_SIDE."""
    img = level(rotate(image, rotation).convert("L"), tilt)
    scale = WORK_SIDE / max(img.size)
    return img.resize(
        (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
        Image.Resampling.BILINEAR,
    )


class Searchable:
    """An image prepared once for matching many templates against it."""

    def __init__(self, img: np.ndarray) -> None:
        """Precompute its spectrum and integral images."""
        self.img = img.astype(np.float64)
        self.shape = self.img.shape
        self.spectrum = np.fft.rfft2(self.img)
        self.ii = np.pad(self.img.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        self.ii2 = np.pad((self.img * self.img).cumsum(0).cumsum(1), ((1, 0), (1, 0)))


def ncc(img: np.ndarray | Searchable, tpl: np.ndarray) -> np.ndarray | None:
    """Normalised cross-correlation of tpl at every valid position in img."""
    prep = img if isinstance(img, Searchable) else Searchable(img)
    th, tw = tpl.shape
    h, w = prep.shape
    if th > h or tw > w or th < 2 or tw < 2:
        return None
    t = tpl.astype(np.float64) - tpl.mean()
    tnorm = float(np.sqrt((t * t).sum()))
    if tnorm < 1e-6:
        return None
    shape = (h, w)
    corr = np.fft.irfft2(prep.spectrum * np.conj(np.fft.rfft2(t, shape)), shape)
    corr = corr[: h - th + 1, : w - tw + 1]
    ii, ii2 = prep.ii, prep.ii2

    def box(s: np.ndarray) -> np.ndarray:
        return s[th:, tw:] - s[:-th, tw:] - s[th:, :-tw] + s[:-th, :-tw]

    n = th * tw
    s1 = box(ii)
    var = box(ii2) - s1 * s1 / n
    flat = var < 1e-2 * n  # featureless areas would give meaningless peaks
    out = corr / (np.sqrt(np.maximum(var, 1e-6)) * tnorm)
    out[flat] = 0.0
    return np.clip(out, -1.0, 1.0)


def _resize(arr: np.ndarray, width: int, height: int) -> np.ndarray:
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    return np.asarray(
        img.resize((max(1, width), max(1, height)), Image.Resampling.BILINEAR), dtype=np.float32
    )


def _crop(arr: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
    x, y, w, h = box
    h_img, w_img = arr.shape
    x0, y0 = max(0, round(x)), max(0, round(y))
    x1, y1 = min(w_img, round(x + w)), min(h_img, round(y + h))
    if x1 - x0 < 2 or y1 - y0 < 2:
        raise ValueError("Region is outside the photo")
    return arr[y0:y1, x0:x1]


def _contrast(arr: np.ndarray) -> np.ndarray:
    lo, hi = np.percentile(arr, (2, 98))
    if hi - lo < 1:
        return np.zeros_like(arr, dtype=np.float32)
    return (np.clip((arr - lo) / (hi - lo), 0, 1) * 255).astype(np.float32)


def _unit(vectors: np.ndarray) -> np.ndarray:
    v = vectors.astype(np.float32).reshape(len(vectors), -1)
    v = v - v.mean(axis=1, keepdims=True)
    norm = np.linalg.norm(v, axis=1, keepdims=True)
    return v / np.maximum(norm, 1e-6)


def cell_centring(cell: np.ndarray) -> float:
    """Share of the digit's strokes in the middle 60% of a drum cell.

    Digits are the brightest 20% of the cell (or darkest, on light drums).
    A divider cutting through a digit pushes strokes to the cell's edges.
    """
    a = _contrast(cell) / 255.0
    h, w = a.shape
    band = a[int(h * 0.15) : max(int(h * 0.15) + 1, int(h * 0.85))]
    if float(np.median(band)) > 0.5:
        band = 1.0 - band
    ink = band >= np.quantile(band, 0.8)
    cols = ink.sum(axis=0).astype(np.float64)
    if cols.sum() == 0:
        return 0.0
    x = np.arange(w)
    inner = (x >= w * 0.2) & (x < w * 0.8)
    return float(cols[inner].sum() / cols.sum())


def digit_labels(value: float, integer_digits: int, decimal_digits: int) -> list[int]:
    """Drum digits of a reading, left to right, e.g. 1234.567 -> 0,1,2,3,4,5,6,7."""
    text = f"{Decimal(str(value)):.{decimal_digits}f}"
    whole, _, frac = text.partition(".")
    if len(whole) > integer_digits:
        raise ValueError(f"{value} has more than {integer_digits} whole-number digits")
    return [int(c) for c in whole.zfill(integer_digits) + frac]


# ----------------------------------------------------------------- data types


@dataclass(slots=True)
class Alignment:
    """Where the reference counter was found in a new photo."""

    image: np.ndarray  # rotated working image the boxes refer to
    angle: float
    scale: float
    x: float
    y: float
    score: float

    def map_box(self, ref_box: np.ndarray, anchor: np.ndarray) -> tuple[float, float, float, float]:
        """Reference-image box -> box in the aligned image."""
        return (
            self.x + (ref_box[0] - anchor[0]) * self.scale,
            self.y + (ref_box[1] - anchor[1]) * self.scale,
            ref_box[2] * self.scale,
            ref_box[3] * self.scale,
        )


@dataclass(slots=True)
class LocalRead:
    """Result of reading one photo."""

    value: float | None = None
    raw: str = ""
    confident: bool = False
    errors: list[str] = field(default_factory=list)
    digits: list[dict[str, Any]] = field(default_factory=list)
    alignment_score: float = 0.0
    meter_score: float | None = None
    meter_changed: bool = False


@dataclass(slots=True)
class Reference:
    """Calibration photo data the new photos are aligned to."""

    rotation: int
    tilt: float
    template: np.ndarray  # grayscale area around the counter
    anchor: np.ndarray  # x, y, w, h of template in the reference work image
    reading: np.ndarray  # x, y, w, h
    meter: np.ndarray | None  # x, y, w, h
    meter_ref: np.ndarray | None  # grayscale meter id area of the current meter
    meter_ref_id: str
    meter_id: str = ""  # meter the calibration was made for
    fit: float | None = None  # cell_centring median on the calibration photo


class DigitModel:
    """Learned drum digits: labelled DIGIT_H x DIGIT_W images."""

    def __init__(self, x: np.ndarray | None = None, y: np.ndarray | None = None) -> None:
        """Start empty or from stored arrays."""
        self.x = x if x is not None else np.zeros((0, DIGIT_H, DIGIT_W), np.uint8)
        self.y = y if y is not None else np.zeros((0,), np.int8)
        self._vecs = _unit(self.x) if len(self.x) else np.zeros((0, DIGIT_H * DIGIT_W))

    def counts(self) -> dict[int, int]:
        """Samples per digit."""
        return {d: int((self.y == d).sum()) for d in range(10)}

    @staticmethod
    def windows(cell: np.ndarray) -> np.ndarray:
        """Shifted DIGIT_H x DIGIT_W views of a slightly larger cell."""
        h, w = cell.shape
        cell = cell[
            int(h * BAND_TOP) : max(int(h * BAND_TOP) + 2, int(h * BAND_BOTTOM)),
            int(w * BAND_INSET) : max(int(w * BAND_INSET) + 2, int(w * (1 - BAND_INSET))),
        ]
        big = _contrast(_resize(cell, DIGIT_W + 2 * SLACK, DIGIT_H + 2 * SLACK))
        views = [
            big[dy : dy + DIGIT_H, dx : dx + DIGIT_W]
            for dy in range(2 * SLACK + 1)
            for dx in range(2 * SLACK + 1)
        ]
        return np.stack(views)

    def scores(self, cell: np.ndarray) -> np.ndarray:
        """Best similarity per digit 0-9; -1 for digits never seen."""
        out = np.full(10, -1.0)
        if not len(self.x):
            return out
        sims = (_unit(self.windows(cell)) @ self._vecs.T).max(axis=0)
        for d in range(10):
            mask = self.y == d
            if mask.any():
                out[d] = float(sims[mask].max())
        return out

    def forget_like(self, cell: np.ndarray, label: int, threshold: float) -> int:
        """Drop samples of other digits at least threshold-similar to the cell."""
        if not len(self.x):
            return 0
        views = self.windows(cell)
        sims = (_unit(views[len(views) // 2][None]) @ self._vecs.T)[0]
        drop = (self.y != label) & (sims >= threshold)
        if not drop.any():
            return 0
        self.x, self.y = self.x[~drop], self.y[~drop]
        self._vecs = _unit(self.x) if len(self.x) else np.zeros((0, DIGIT_H * DIGIT_W))
        return int(drop.sum())

    def add(self, cell: np.ndarray, label: int) -> bool:
        """Learn a cell; False if an almost identical sample is already known."""
        views = self.windows(cell)
        centre = views[len(views) // 2]
        mask = self.y == label
        if mask.any() and float((_unit(centre[None]) @ self._vecs[mask].T).max()) > NOVELTY:
            return False
        if mask.sum() >= MAX_PER_LABEL:
            oldest = int(np.flatnonzero(mask)[0])
            self.x = np.delete(self.x, oldest, axis=0)
            self.y = np.delete(self.y, oldest)
        self.x = np.concatenate([self.x, centre[None].astype(np.uint8)])
        self.y = np.concatenate([self.y, np.array([label], np.int8)])
        self._vecs = _unit(self.x)
        return True


# --------------------------------------------------------------------- reader


class LocalReader:
    """Reference + learned digits of one profile, kept in a folder."""

    def __init__(self, folder: Path) -> None:
        """Use folder for the model files; call load() next."""
        self.folder = folder
        self.reference: Reference | None = None
        self.model = DigitModel()
        # Outcome of the last learn(): learned, nothing_new, no_reference,
        # weak_alignment, cut_off or conflict (the photo lines up well, but the
        # digits learned before do not match its confirmed value).
        self.last_learn = ""

    # ------------------------------------------------------------ persistence

    def load(self) -> None:
        """Read stored files, if any."""
        ref = self.folder / _REFERENCE
        if ref.is_file():
            with np.load(ref, allow_pickle=False) as d:
                has_meter = bool(d["has_meter"])
                has_meter_ref = bool(d["has_meter_ref"])
                self.reference = Reference(
                    rotation=int(d["rotation"]),
                    tilt=float(d["tilt"]) if "tilt" in d else 0.0,
                    template=d["template"].astype(np.float32),
                    anchor=d["anchor"],
                    reading=d["reading"],
                    meter=d["meter"] if has_meter else None,
                    meter_ref=d["meter_ref"].astype(np.float32) if has_meter_ref else None,
                    meter_ref_id=str(d["meter_ref_id"]),
                    meter_id=str(d["meter_id"]) if "meter_id" in d else "",
                    fit=float(d["fit"]) if "fit" in d and float(d["fit"]) >= 0 else None,
                )
        digits = self.folder / _DIGITS
        if digits.is_file():
            with np.load(digits, allow_pickle=False) as d:
                if d["x"].shape[1:] == (DIGIT_H, DIGIT_W):
                    self.model = DigitModel(d["x"], d["y"])

    def _save_reference(self) -> None:
        ref = self.reference
        assert ref is not None
        self.folder.mkdir(parents=True, exist_ok=True)
        empty = np.zeros((1, 1), np.uint8)
        with (self.folder / _REFERENCE).open("wb") as f:
            np.savez_compressed(
                f,
                rotation=np.array(ref.rotation),
                tilt=np.array(ref.tilt),
                template=np.clip(ref.template, 0, 255).astype(np.uint8),
                anchor=ref.anchor,
                reading=ref.reading,
                has_meter=np.array(ref.meter is not None),
                meter=ref.meter if ref.meter is not None else np.zeros(4),
                has_meter_ref=np.array(ref.meter_ref is not None),
                meter_ref=(
                    np.clip(ref.meter_ref, 0, 255).astype(np.uint8)
                    if ref.meter_ref is not None
                    else empty
                ),
                meter_ref_id=np.array(ref.meter_ref_id),
                meter_id=np.array(ref.meter_id),
                fit=np.array(-1.0 if ref.fit is None else ref.fit),
            )

    def _save_digits(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / _DIGITS).open("wb") as f:
            np.savez_compressed(f, x=self.model.x, y=self.model.y)

    def stats(self) -> dict[str, Any]:
        """For the panel."""
        return {
            "calibrated": self.reference is not None,
            "digits_learned": self.model.counts(),
            "meter_reference": self.reference.meter_ref_id if self.reference else None,
            "calibrated_for": self.reference.meter_id if self.reference else None,
            "box_fit": None if self.reference is None or self.reference.fit is None
            else round(self.reference.fit, 2),
            "box_fit_ok": self.reference is None
            or self.reference.fit is None
            or self.reference.fit >= FIT_MIN_CENTRED,
        }

    def calibrated_for(self, meter_id: str) -> bool:
        """Whether the reference was made for this meter (unknown counts as yes)."""
        ref = self.reference
        return ref is not None and (not ref.meter_id or ref.meter_id == meter_id)

    def adopt_meter(self, meter_id: str) -> None:
        """Keep the calibration for a new meter of the same model in the same place."""
        if self.reference is None:
            return
        self.reference.meter_id = meter_id
        self._save_reference()

    # ------------------------------------------------------------ calibration

    def set_reference(self, image: Image.Image, calibration: dict[str, Any], meter_id: str) -> None:
        """Make the given photo the reference for alignment."""
        regions = calibration.get("regions") or {}
        if not valid_region(regions.get("reading")):
            raise ValueError("Draw the reading region first")
        rotation = int(calibration.get("rotation", 0))
        tilt = float(calibration.get("tilt") or 0.0)
        work = np.asarray(to_work(image, rotation, tilt), dtype=np.float32)
        h, w = work.shape

        def px(region: dict[str, float]) -> np.ndarray:
            return np.array(
                [region["x"] * w, region["y"] * h, region["w"] * w, region["h"] * h], np.float64
            )

        reading = px(regions["reading"])
        mx, my = reading[2] * ANCHOR_MARGIN_X, reading[3] * ANCHOR_MARGIN_Y
        x0, y0 = max(0.0, reading[0] - mx), max(0.0, reading[1] - my)
        x1 = min(float(w), reading[0] + reading[2] + mx)
        y1 = min(float(h), reading[1] + reading[3] + my)
        anchor = np.array([round(x0), round(y0), round(x1) - round(x0), round(y1) - round(y0)], np.float64)
        meter = px(regions["meter_id"]) if valid_region(regions.get("meter_id")) else None
        self.reference = Reference(
            rotation=rotation,
            tilt=tilt,
            template=_crop(work, tuple(anchor)),
            anchor=anchor,
            reading=reading,
            meter=meter,
            meter_ref=_crop(work, tuple(meter)) if meter is not None else None,
            meter_ref_id=meter_id if meter is not None else "",
            meter_id=meter_id,
        )
        n = int(calibration.get("integer_digits") or 0) + int(calibration.get("decimal_digits") or 0)
        if n:
            align = Alignment(work, 0.0, 1.0, float(anchor[0]), float(anchor[1]), 1.0)
            try:
                self.reference.fit = float(np.median([cell_centring(c) for c in self._cells(align, n)]))
            except ValueError:
                self.reference.fit = 0.0
        self._save_reference()

    def set_meter_reference(
        self,
        image: Image.Image,
        meter_id: str,
        value: float | None = None,
        integer_digits: int = 0,
        decimal_digits: int = 0,
    ) -> bool:
        """Adopt a new meter of the same model from a photo of it.

        If the photo lines up with the reference, the calibration fits the new
        meter: it is kept for it, and the serial number area is remembered.
        Returns False when the photo does not line up (recalibrate instead).
        """
        ref = self.reference
        if ref is None:
            return False
        align = self.align(image)
        if align is None or align.score < SURE_ALIGN_SCORE:
            return False
        if value is not None and integer_digits:
            labels = digit_labels(value, integer_digits, decimal_digits)
            if not self._agrees(align, labels):
                return False
        ref.meter_id = meter_id
        if ref.meter is None:
            self._save_reference()
            return True
        ref.meter_ref = _crop(align.image, align.map_box(ref.meter, ref.anchor))
        ref.meter_ref = _resize(ref.meter_ref, round(ref.meter[2]), round(ref.meter[3]))
        ref.meter_ref_id = meter_id
        self._save_reference()
        return True

    # -------------------------------------------------------------- alignment

    def align(self, image: Image.Image) -> Alignment | None:
        """Find the reference counter in a photo.

        1. Coarse search over the whole photo at every angle and scale.
        2. The best few hits at clearly different scales are refined, each in a
           window around its own position: a small template can match random
           texture by chance, so the coarse winner is not trusted on its own.
        3. Each is matched at full resolution; the best full-resolution score wins.
        """
        ref = self.reference
        if ref is None:
            return None
        work_img = to_work(image, ref.rotation, ref.tilt)
        fill = int(np.asarray(work_img).mean())
        tpl = ref.template
        th, tw = tpl.shape
        # Room for a counter near the edge of the photo, or for a close-up where
        # the calibration area runs off the photo: grows with the largest scale.
        grow = max(1.0, SCALES[-1] / 2)
        work_img = ImageOps.expand(
            work_img,
            border=(round(tw * EDGE_PAD * grow), round(th * EDGE_PAD * grow)),
            fill=fill,
        )
        rotated_cache: dict[float, tuple[Image.Image, np.ndarray]] = {}

        def rotated(angle: float) -> tuple[Image.Image, np.ndarray]:
            key = round(angle, 3)
            if key not in rotated_cache:
                img = (
                    work_img
                    if key == 0
                    else work_img.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=fill)
                )
                small = np.asarray(
                    img.resize((img.width // COARSE, img.height // COARSE), Image.Resampling.BOX),
                    dtype=np.float32,
                )
                rotated_cache[key] = (img, small)
            return rotated_cache[key]

        def coarse_tpl(scale: float) -> np.ndarray:
            return _resize(tpl, round(tw * scale / COARSE), round(th * scale / COARSE))

        # 1. Coarse search: the best position for every angle and scale.
        hits: list[tuple[float, float, float, int, int]] = []
        for angle in ANGLES:
            small = Searchable(rotated(angle)[1])
            for scale in SCALES:
                scores = ncc(small, coarse_tpl(scale))
                if scores is None:
                    continue
                y, x = np.unravel_index(int(scores.argmax()), scores.shape)
                hits.append((float(scores[y, x]), angle, scale, int(x), int(y)))
        if not hits:
            return None
        hits.sort(reverse=True)
        candidates: list[tuple[float, float, float, int, int]] = []
        for hit in hits:
            if all(abs(np.log(hit[2] / c[2])) > np.log(1.25) for c in candidates):
                candidates.append(hit)
            if len(candidates) == CANDIDATES:
                break

        def refine_coarse(hit: tuple[float, float, float, int, int], angles, scales):
            """Best hit near the given one, searching a window of the coarse image."""
            best = hit
            _, a0, s0, x0, y0 = hit
            for angle in angles:
                small = rotated(angle)[1]
                for scale in scales:
                    t = coarse_tpl(scale)
                    m = max(6, int(0.15 * t.shape[1])) + int(abs(angle - a0) * 4)
                    wx, wy = max(0, x0 - m), max(0, y0 - m)
                    window = small[wy : wy + t.shape[0] + 2 * m, wx : wx + t.shape[1] + 2 * m]
                    scores = ncc(window, t)
                    if scores is None:
                        continue
                    y, x = np.unravel_index(int(scores.argmax()), scores.shape)
                    if float(scores[y, x]) > best[0]:
                        best = (float(scores[y, x]), angle, scale, int(wx + x), int(wy + y))
            return best

        best: Alignment | None = None
        for hit in candidates:
            a0, s0 = hit[1], hit[2]
            hit = refine_coarse(
                hit, (a0 - 2.0, a0, a0 + 2.0), (s0 * 0.94, s0 * 0.97, s0, s0 * 1.03, s0 * 1.06)
            )
            a0, s0 = hit[1], hit[2]
            hit = refine_coarse(
                hit, (a0 - 1.0, a0 - 0.5, a0, a0 + 0.5, a0 + 1.0), (s0 * 0.985, s0, s0 * 1.015)
            )
            _, angle, scale, cx, cy = hit
            # 3. Full resolution around the coarse hit.
            full = np.asarray(rotated(angle)[0], dtype=np.float32)
            t = _resize(tpl, round(tw * scale), round(th * scale))
            margin = COARSE * 3
            x0, y0 = max(0, cx * COARSE - margin), max(0, cy * COARSE - margin)
            window = full[y0 : y0 + t.shape[0] + 2 * margin, x0 : x0 + t.shape[1] + 2 * margin]
            scores = ncc(window, t)
            if scores is None:
                continue
            y, x = np.unravel_index(int(scores.argmax()), scores.shape)
            found = Alignment(full, angle, scale, float(x0 + x), float(y0 + y), float(scores[y, x]))
            if best is None or found.score > best.score:
                best = found
        return best

    # ---------------------------------------------------------------- reading

    def _cells(self, align: Alignment, n: int) -> list[np.ndarray]:
        ref = self.reference
        assert ref is not None
        x, y, w, h = align.map_box(ref.reading, ref.anchor)
        cw = w / n
        cells = []
        for i in range(n):
            pad = cw * CELL_INSET
            cells.append(_crop(align.image, (x + i * cw + pad, y, cw - 2 * pad, h)))
        return cells

    def read(
        self, image: Image.Image, integer_digits: int, decimal_digits: int, meter_id: str
    ) -> LocalRead:
        """Read the counter; never raises for a bad photo, it reports errors."""
        res = LocalRead()
        if self.reference is None:
            res.errors.append("Calibrate the reading region first")
            return res
        align = self.align(image)
        if align is None:
            res.errors.append("The counter was not found on the photo")
            return res
        res.alignment_score = round(align.score, 3)
        if align.score < MIN_ALIGN_SCORE:
            res.errors.append(
                f"The counter was not found reliably (match {align.score:.2f});"
                " take the photo from about where the calibration photo was taken"
            )
            return res
        try:
            cells = self._cells(align, integer_digits + decimal_digits)
        except ValueError:
            res.errors.append("The counter is cut off on the photo")
            return res

        res.meter_score, res.meter_changed = self._check_meter(align, meter_id)

        if not len(self.model.x):
            res.errors.append("No digits learned yet: enter this reading to teach it")
            return res
        per_cell = [self.model.scores(c) for c in cells]
        chosen = self._resolve(per_cell, res)
        res.raw = "".join(str(d) for d in chosen)
        whole, frac = res.raw[:integer_digits], res.raw[integer_digits:]
        res.value = round(int(whole) + (int(frac) / 10 ** len(frac) if frac else 0.0), 6)
        res.confident = not res.errors
        return res

    def _resolve(self, per_cell: list[np.ndarray], res: LocalRead) -> list[int]:
        """Pick a digit per drum, right to left so rolling drums use their neighbour."""
        n = len(per_cell)
        chosen = [0] * n
        unseen = [d for d, c in self.model.counts().items() if c == 0]
        for i in range(n - 1, -1, -1):
            scores = per_cell[i]
            order = np.argsort(scores)[::-1]
            first, second = int(order[0]), int(order[1])
            s1, s2 = float(scores[first]), float(scores[second])
            info: dict[str, Any] = {"digit": first, "score": round(s1, 3), "second": second}
            pick = first
            # A drum between two numbers matches both of them only partly. Neighbouring
            # digits often look alike (5/6, 8/9), so a clean match is never "rolling".
            rolling = (
                (first - second) % 10 in (1, 9)
                and s2 >= ROLL_MIN_SCORE
                and s1 < ROLL_MAX_SCORE
            )
            if i == n - 1:
                pass  # the last drum turns all the time; its best guess is good enough
            elif rolling:
                lower = second if (first - second) % 10 == 1 else first
                right = chosen[i + 1]
                # Right neighbour at 0-4: the carry happened, so the upper digit shows.
                pick = (lower + 1) % 10 if right <= 4 else lower
                info["rolling"] = True
            elif s1 < DIGIT_MIN_SCORE or s1 - s2 < DIGIT_MIN_MARGIN:
                res.errors.append(f"Drum {i + 1} is unclear (best {first} at {s1:.2f})")
            info["digit"] = pick
            chosen[i] = pick
            res.digits.insert(0, info)
        if unseen:
            # A digit never seen would be matched to a look-alike, so nothing is
            # accepted automatically until all ten digits have been learned.
            res.errors.append("Still learning, digits not seen yet: " + ", ".join(map(str, unseen)))
        return chosen

    def _check_meter(self, align: Alignment, meter_id: str) -> tuple[float | None, bool]:
        ref = self.reference
        assert ref is not None
        if ref.meter is None or ref.meter_ref is None or ref.meter_ref_id != meter_id:
            return None, False
        x, y, w, h = align.map_box(ref.meter, ref.anchor)
        mx, my = w * 0.15, h * 0.3
        try:
            area = _crop(align.image, (x - mx, y - my, w + 2 * mx, h + 2 * my))
        except ValueError:
            return None, False
        tpl = _resize(ref.meter_ref, round(w), round(h))
        scores = ncc(area, tpl)
        if scores is None:
            return None, False
        best = float(scores.max())
        return round(best, 3), best < METER_MIN_SCORE

    # --------------------------------------------------------------- learning

    def learn(
        self,
        image: Image.Image,
        value: float,
        integer_digits: int,
        decimal_digits: int,
        corrected: Iterable[int] = (),
    ) -> int:
        """Learn the drum digits of a confirmed reading; returns samples added.

        corrected: drums (0 = leftmost) a person corrected after the reader
        read them wrongly. Those are learned even where the reader was sure
        of another digit, and samples of other digits that look the same
        (usually learned from this very photo when it was saved with the
        wrong value) are removed.

        Sets last_learn. A "conflict" on photos that line up well, again and
        again, means the boxes do not fit the drums (or the digit count is
        wrong): each cell then holds parts of two drums, which the digits
        learned from one photo never match on the next.
        """
        if self.reference is None:
            self.last_learn = "no_reference"
            return 0
        labels = digit_labels(value, integer_digits, decimal_digits)
        align = self.align(image)
        if align is None or align.score < SURE_ALIGN_SCORE:
            self.last_learn = "weak_alignment"
            return 0
        try:
            cells = self._cells(align, len(labels))
        except ValueError:
            self.last_learn = "cut_off"
            return 0
        if not self._agrees(align, labels, cells):
            self.last_learn = "conflict"
            return 0
        added = 0
        corrected = set(corrected)
        changed = False
        for i, (cell, label) in enumerate(zip(cells, labels, strict=True)):
            if i in corrected:
                changed |= self.model.forget_like(cell, label, CORRECTION_FORGET) > 0
                added += self.model.add(cell, label)
                continue
            scores = self.model.scores(cell)
            other = max(float(scores[d]) for d in range(10) if d != label)
            if self.model.counts()[label]:
                typo = other >= LOOKS_LIKE_OTHER and other > float(scores[label]) + 0.05
            else:
                typo = other >= LOOKS_IDENTICAL
            if typo:
                continue
            added += self.model.add(cell, label)
        if added or changed:
            self._save_digits()
        self.last_learn = "learned" if added else "nothing_new"
        return added

    def _agrees(
        self, align: Alignment, labels: list[int], cells: list[np.ndarray] | None = None
    ) -> bool:
        """Whether the digits already learned match the confirmed value on this photo.

        A photo can line up at the wrong place with a fair score; its cells then
        hold something else and would teach the reader garbage.
        """
        try:
            cells = cells or self._cells(align, len(labels))
        except ValueError:
            return False
        known = [
            float(self.model.scores(cell)[label])
            for cell, label in zip(cells, labels, strict=True)
            if self.model.counts()[label]
        ]
        if not known:
            return True
        agree = sum(score >= LEARN_AGREE_SCORE for score in known)
        return agree >= max(1, round(len(known) * 0.75))

    def forget_digits(self) -> None:
        """Start learning from scratch."""
        self.model = DigitModel()
        (self.folder / _DIGITS).unlink(missing_ok=True)
