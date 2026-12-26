# How the built-in reader works

The built-in reader (`local_reader.py`) reads a drum counter with plain image
processing: numpy and Pillow, both shipped with Home Assistant. It runs in an
executor thread and needs no model download and no internet.

It doesn't try to read *any* meter. It learns *one* meter from the person's own
confirmed photos. That's what makes it small and dependable: the digits on one
meter always look the same, only the light, distance and angle change.

```
photo ──► straighten ──► align to reference ──► cut drums ──► match digits ──► value
                              │                                    ▲
                 calibration photo + boxes             digits learned from confirmed photos
```

## 1. Reference

When a calibration is saved, the calibration photo is:

1. rotated by 0/90/180/270° and straightened by the tilt angle, so the drums are level;
2. scaled so its longer side is 1600 px (`WORK_SIDE`);
3. cropped to an **anchor** around the reading box: the box plus 12% of its width
   on each side and 50% of its height above and below. The anchor is the template
   new photos are searched for. The frame and print around the drums make it
   distinctive.

The reading box and the meter id box are stored relative to the anchor, together
with a grey image of the serial number area. Everything is saved to
`.storage/gas_meter_reader/<entry id>/reference.npz`.

## 2. Alignment

A new photo is rotated and straightened the same way, then the anchor is searched
for with **normalised cross-correlation** (NCC), computed with FFTs:

1. **Coarse pass**, at a quarter of the resolution: angles −4°, 0°, +4°, and 19
   scales from 0.33× to 2.6× the size on the reference photo, in steps of about
   12%. That covers a photo from about three times further away to two and a half
   times closer.
2. The best **3 candidates** at clearly different scales (more than 1.25× apart)
   are kept. A photo from far away can match a spurious small-scale spot, so more
   than one is checked.
3. Each candidate is **refined**: finer angles (±2°, then ±1° and ±0.5°) and scales
   (±6%, then ±1.5%) around it, still coarse; then at **full resolution** in a
   small window.
4. The best full-resolution score wins. Its position, scale and angle map the
   reading box onto the photo.

| Score | Meaning |
|---|---|
| < 0.5 (`MIN_ALIGN_SCORE`) | Counter not found: *Could not read*. |
| 0.5 – 0.8 | Found, readable, but not trusted for learning. |
| ≥ 0.8 (`SURE_ALIGN_SCORE`) | Sure: a confirmed reading on this photo may teach the reader. |

## 3. Drum cells

The mapped reading box is split into equal cells, one per drum, and 6% of the
cell width is trimmed from each side. For matching, the middle of the cell is
used: 15%–85% of its height (the digit, not the half-visible digits above and
below) and all but 8% on each side. It is grey, contrast-normalised and resized
to **28 × 44 px**, plus a 2 px margin for the shifts below.

## 4. Digit matching

The model is a list of learned 28 × 44 samples with their digit, at most 40 per
digit (`MAX_PER_LABEL`; the oldest is dropped). A cell is compared with every
sample by cosine similarity of the normalised pixels, allowing a shift of up to
2 px each way (`SLACK`), since cells never line up to the pixel. Each digit's
score is its best sample's similarity.

The drums are decided **right to left**, so a turning drum can use its neighbour:

- **The last drum** turns all the time; its best match is taken as it is.
- **A rolling drum**, caught between two numbers, matches two neighbouring digits
  partly (the second at least 0.55, the first below 0.85). If the drum to its
  right shows 0–4, the carry has happened and the upper digit counts, otherwise
  the lower one.
- **An unclear drum**: best score below 0.70 or less than 0.04 ahead of the
  second best. The reading is held for review with that drum named.
- **Unseen digits**: until all ten digits have samples, every reading is held. A
  digit never seen would otherwise be matched to a look-alike (6 for 5, 9 for 8).

## 5. Meter id check

If a meter id box was drawn, its area on the new photo is compared (NCC) with the
serial number image from the reference. Below 0.7 (`METER_MIN_SCORE`) the meter
probably changed, and the reading is held as *Different meter?*. The check only
runs while the reference was taken from the installed meter.

## 6. Learning

When a reading with a photo is confirmed (or saved automatically), its value is
turned into drum digits (`6005.592` with 5 + 3 digits is `0 6 0 0 5 5 9 2`) and
each cell is learned under its digit. Several guards keep wrong samples out:

| Guard | Why |
|---|---|
| Alignment must be ≥ 0.8 | A photo matched at the wrong spot would teach garbage. |
| **Agreement** check: of the drums whose digit is already known, at least 75% must match it with a score ≥ 0.6 (`LEARN_AGREE_SCORE`) | Same reason; also catches boxes that don't fit. |
| **Typo guard**: a drum that looks very much like *another* known digit (≥ 0.9, and clearly better than the typed digit) is skipped | A typo in the confirmed value would otherwise teach a wrong digit. |
| **Novelty**: a sample almost identical (> 0.97) to a known one of the same digit isn't added | Keeps the model small and varied. |

Each learn ends with an outcome: `learned`, `nothing_new`, `conflict`,
`weak_alignment`, `cut_off` or `no_reference`. Two `conflict`s in a row on
well-aligned photos raise the **Check the calibration** warning in the panel and
a notification: the boxes don't fit the drums or the digit count is wrong.

### Learning from a correction

A misread that was saved automatically has already been learned: its cells were
added under the wrong digits, so the same mistake would come back. When such a
reading is corrected:

- the drums where the correction differs from what the reader read are found by
  comparing the record's raw digits with the new value;
- if 1 to 3 drums differ (more is more likely a typo or a different photo), those
  drums are learned **even where the typo guard would skip them**;
- samples of *other* digits at least 0.93 similar to the corrected cell are
  **removed** (`forget_like`): those are the wrong samples from this very photo.

Learned digits are saved in `.storage/gas_meter_reader/<entry id>/digits.npz`.

## Limits

- Digital (LCD) meters and dial (clock-hand) meters aren't supported: only drum counters.
- One reference per profile. A meter photographed from completely different sides
  (e.g. front and from below) needs the side of the calibration photo.
- Very strong glare or a dirty window can hide a drum. The reading is held, not guessed.
- The search covers ±4° (more after straightening) and 0.33×–2.6× size. Photos
  outside that are reported as *Could not read*.
