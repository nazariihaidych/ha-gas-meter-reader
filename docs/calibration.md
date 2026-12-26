# Calibration

Calibration tells the built-in reader where the counter is on a reference photo
and how many digits it has. The AI engine doesn't need it, though a reading box
helps it on photos with a lot of background. Only administrators can calibrate.

## When to calibrate

- Once, after the first photo.
- After a meter replacement, when the panel asks for it.
- When the panel shows **Check the calibration**: confirmed photos keep
  contradicting what was learned, which nearly always means the box doesn't fit
  the drums or the digit count is wrong.

## The three steps

Open **Calibrate**. It works on the latest photo; take a good one first: straight
on, sharp, no glare on the drums.

### 1. Straighten

The photo is straightened automatically the first time you open Calibrate: the
counter's edges are found and the photo is turned so they are level. If that's not
quite right, use the **tilt slider** (±15°, in quarter degrees) until the row of
drums is level, or press **Straighten automatically** after drawing a rough reading
box: it then looks only at the counter. **Rotate 90°** turns a sideways photo.
Boxes already drawn follow the meter when the tilt changes.

### 2. Draw the boxes

Tap **Draw** on a box, then drag over the photo:

- **Reading** (green): around the drums only, from the left edge of the first
  black drum to the right edge of the last red drum. Not the frame, not the `m³`
  label.
- **Meter id** (cyan, optional): around the printed serial number or its barcode.
  The reader doesn't read it as text: it compares that area with later photos to
  notice a replaced meter.

Set **black digits** (whole cubic metres) and **red digits** (the fraction). On a
typical meter: 5 black and 3 red, or 5 and 2. Count only digit drums: many meters
have a last red wheel with a reflector or a fine test dial that is not a digit;
leave it out of the box and the count.

**Yellow dividers** are drawn inside the reading box, one between each pair of
drums. Each must fall in the gap between two drums, with every digit in the middle
of its cell. **Check the digits**, under the photo, shows the box enlarged;
**Zoom to the counter** zooms the photo itself. With a box selected, the move and
width buttons shift it or make it wider or narrower in small steps. If the
dividers drift towards one end, the box is too wide or the digit count is wrong.

**Clear** removes a box.

### 3. Test and save

**Save calibration** stores it. **Test on the latest photo** then reads the latest
photo again with the saved calibration, so you see straight away what it reads.

The photo you calibrated on becomes the **reference**: new photos are aligned to
it. After saving, the reader learns again from the confirmed photos in History,
in the background. The learned digits are kept, unless the panel was showing
**Check the calibration**: digits learned through a box that didn't fit are
useless, so they are forgotten first and learned again.

## What it has learned

Under the calibration, *What it has learned* shows how many samples of each digit
0–9 the reader has. A digit with 0 samples is shown dimmed; until every digit has
been seen at least once, readings wait for you.

- **Learn from past readings**: goes through confirmed photos in History and
  learns from them again. Useful after a new calibration.
- **Forget learned digits**: starts learning from zero. Use it if a lot of wrong
  readings were confirmed.

It also says whether the meter id check is on: it compares the serial number area
only on photos of the meter the reference was taken from.

## Common calibration mistakes

| Symptom | Cause |
|---|---|
| The last digit is always wrong or unsure | The box ends before the last drum, or includes the `m³` label. |
| Every reading waits with *conflict* / **Check the calibration** | Wrong digit count, or the box includes the frame. The dividers don't fall between drums. |
| *Could not read* on most photos | The reference photo is blurred or has glare; calibrate on a sharper one. |
| Readings fine close up, fail far away | Very far: the drums are too small. Fill at least a third of the photo width. |
