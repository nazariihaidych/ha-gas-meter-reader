# Troubleshooting

## Readings

**Every reading waits for me, even clear ones.**
Look at *Calibrate → What it has learned*. Until every digit 0–9 has at least one
sample, nothing is saved automatically. Digits that rarely appear on your meter
(often the first black drums) take longest; typing readings of photos showing
them, or **Learn from past readings**, speeds it up.

**"Drum N is unclear".**
The drum doesn't clearly match any learned digit: glare, blur or a drum turning.
Confirm the right value. The reader learns this look of the digit too.

**"The counter was not found" / *Could not read*.**
The photo couldn't be matched to the calibration photo. Usual causes: much further
away or closer than the calibration photo (more than about 3× or 2.6×), a strong
angle, glare over the frame, or the photo is of something else. Take it straight
on, about as far as when calibrating.

**The same digit is misread every time.**
Correct the reading with **✎ Correct** in History: the reader learns the right
digit and drops the wrong samples. If many readings are wrong, check the
calibration (yellow dividers between drums); after fixing it, **Forget learned
digits** and **Learn from past readings**.

**"Check the calibration" card / notification.**
Confirmed photos keep contradicting what the reader learned. The reading box
doesn't fit the drums, or the number of black or red digits is wrong. Fix the
box so every yellow divider sits between two drums and save.

**A reading is held as "lower than the previous one", but it's right.**
Either the previous reading was wrong (correct it in History), or the meter was
replaced (use **Change meter** on the Meter tab).

**A reading is held for "more gas per day than the limit".**
Raise *Most gas expected per day* in the options if your use really is that high,
or confirm it once.

**"Different meter?" although the meter is the same.**
The serial number area looks different: glare, a sticker, or the meter id box
covers something that changes. Confirm the reading. If it happens often, redraw
the meter id box tightly around the printed number, or clear it.

## AI Task

**"Choose an AI Task entity".** The AI engine needs one: set it in the options.

**"Not in a media folder, so the AI Task cannot see the photo".** The photo folder
option must be inside one of Home Assistant's media folders.

**Readings are often a digit off.** Draw a reading box in Calibrate so the AI gets
a close-up, and try a stronger vision model.

## Energy dashboard

**A false bar or a negative bar after a wrong reading.**
Correct the reading in History. The statistics are fixed within about two hours,
see [Corrections and the Energy dashboard](energy.md). For changes over 10%, or
if the recorder was off, fix them in *Developer tools → Statistics → Adjust sum*.

**All gas of the month is in one hour.**
That's expected: consumption between two photos is counted in the hour the second
reading was saved. Take photos more often for finer bars.

## Panel

**The panel doesn't show the new version after an update.**
Reload the page. In the phone app: *Settings → Companion app → Debugging → Reset
frontend cache*, or close and reopen the app.

**The Calibrate tab is missing.** Calibration is for administrators only.

**The camera doesn't open from *Take a photo*.**
The app needs camera permission. In a desktop browser it opens a file chooser.

## Reminders

**No reminder arrives.** Check *Remind me* is on, the notify service name is
right (e.g. `notify.mobile_app_phone`; a wrong name is logged as a warning), and
use **Send a test reminder** in the panel.

## Logs

Add to `configuration.yaml` for more detail:

```yaml
logger:
  logs:
    custom_components.gas_meter_reader: debug
```

Before sharing logs or screenshots in an issue, remove your house id and meter
serial number.
