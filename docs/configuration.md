# Configuration

The house id is fixed when the profile is created; everything else is changed in
**Settings → Devices & services → Gas Meter Reader → Configure**. Saving the
options takes effect at once, with no restart.

## Options

| Option | Default | Meaning |
|---|---|---|
| Installed meter id | — | The serial number of the meter now on the wall. Change it when the meter is replaced; the old id and its readings stay in History. Prefer **Meter replaced?** in the panel, which also asks whether the new meter is the same model (see below). |
| How photos are read | Built-in | `local` (built-in), `ai_task` or `manual`. |
| AI Task entity | — | Required for the AI engine. |
| Photo folder | `<media>/gas_meter_reader` | Root of the photo archive. Must be inside a Home Assistant media folder, so the photos can be shown and passed to an AI Task. |
| Use the time stored in the photo | on | Use the EXIF capture time as the reading time, so a photo uploaded the next day still counts for the day it was taken. Off: the upload time is used. |
| Switch to a new meter id automatically | off | With the AI engine, which reads the serial number: a photo showing a different id switches the profile to it. Off: such a photo waits for you as *Meter id changed?*. |
| Most gas expected per day | 50 m³ | A reading implying more gas per day than this since the last one is held for review. Set it to about three times your winter maximum. 0 turns the check off. |
| Remind me to photograph the meter | on | Turns reminders on and off. |
| Remind when the last photo is older than | 30 days | How old the last photo must be before a reminder is sent. |
| Reminder time | 19:00 | Time of day the reminder goes out. |
| Repeat the reminder every | 1 day | Until a photo arrives. |
| Notify services | — | One or more `notify.*` services, e.g. `notify.mobile_app_phone`. The reminder links to the panel. |
| Also show reminders in Home Assistant notifications | on | A persistent notification in the sidebar as well. |

## Several houses or meters

Add the integration once per house id. Each profile has its own panel tab (the
panel lists all profiles), sensors, photo folder, reminders and its own learned
digits.

## Meter replacement

In the panel: **Meter replaced? → enter the new id**. You are asked whether the
new meter is **the same model**:

- **Same model**: the learned digits are kept, because the drums look the same.
  The next photo of the new meter is checked against the calibration: if it lines
  up, the calibration is kept; if not, the panel asks you to calibrate again.
- **Different model**: the learned digits are forgotten and the panel asks for a
  new calibration. Until then nothing is saved automatically, because another
  model can line up with the old calibration well enough to fool the reader.

The new meter usually starts from zero or a low number. The first reading on the
new id is not compared with the old meter's readings, so it isn't held as
"lower than before". Home Assistant's statistics see a drop of more than 10% as a
meter reset and start a new cycle, so the Energy dashboard stays right.

Only administrators can change the meter id, in the options or the panel.
