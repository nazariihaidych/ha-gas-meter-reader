# Using the panel

The **Gas meter** panel in the sidebar is where you add readings, check the ones
the reader wasn't sure about, correct mistakes and calibrate. It is made for the
Home Assistant phone app: big buttons, the camera opens straight from it, and
the menu button (☰) opens the sidebar on a narrow screen.

With several profiles, a selector at the top switches between them.

## Tabs

| Tab | What's there |
|---|---|
| **Meter** | The last reading, readings waiting for you, *Add a reading*, meter replacement and reminders. |
| **History** | Every reading with its photo, newest first. Any saved reading can be corrected here. |
| **Calibrate** | Administrators only. Box, digit counts and straightening for the built-in reader, and what it has learned. |
| **Help** | The same guidance as these docs, in short, inside the app. |

## Add a reading

**Photo**: *Take a photo* opens the camera; *Choose from gallery* takes an
existing photo. The photo is uploaded to Home Assistant and read straight away.

**Type digits**: type the reading without a photo, e.g. `06005.592`. Black digits,
a dot or comma, then all red digits. Leading zeros may be left out.

Tips for a photo the reader gets right:

- Hold the phone straight in front of the counter, not at an angle.
- Fill about half the width of the photo with the meter; the drums must be sharp.
- Avoid reflections on the window over the drums: use the flash only if it doesn't glare.
- Distance doesn't have to match the calibration photo: about three times further
  away to two and a half times closer is found.

Other ways to send a photo, for example from an automation, are in
[Entities, services and automations](automation.md).

## Readings waiting for you

A reading that isn't saved automatically appears under **Waiting for you**, with
the photo, the reader's best guess and why it stopped:

| Status | Why | What to do |
|---|---|---|
| **Check this reading** | Some digits were unclear, the reading is lower than the last one, or it implies more gas per day than the set maximum. | Look at the photo, fix the value if needed and press **Confirm**. |
| **Different meter?** | The serial number area doesn't look like your meter's, or the AI read a different id. | If the meter was replaced: **Same model** / **Different model**. If not, confirm the reading. |
| **Could not read** | The counter wasn't found on the photo. | Type the reading and confirm, or **Reject** the photo. |
| **Type the reading** | Manual engine, or the built-in reader isn't calibrated yet. | Type and confirm. |

**Confirm** saves the value (corrected or not); the built-in reader learns the
digits on that photo. **Reject** throws the reading away; the photo stays in the
archive. **Read again** reads the photo once more, e.g. after a new calibration.

What you type in a card is kept while you switch tabs.

## History and corrections

History lists every reading, newest first, 25 per page: the photo thumbnail (tap
it to see it large), the value, when the photo was taken, the meter id and the
status. Readings typed without a photo show a keyboard icon and *typed*. The
page buttons are at the top and the bottom of the list. Above them, a line shows
how many readings and photos there are and how much space they take.

A saved reading that turns out wrong can be fixed:

1. Press **✎ Correct** next to it (or **Wrong? Correct it** under the last reading
   on the Meter tab).
2. The photo opens large with the value in a box. Type what the counter shows and
   press **Save correction**, or **Reject this reading** to remove it.

What a correction does to the reader and the Energy dashboard is explained in
[Corrections and the Energy dashboard](energy.md).

### Deleting a reading

Administrators see **🗑 Delete** on every reading. It asks first, with **Also
delete the photo file** ticked. Deleting removes the reading from History for
good; folders left empty are removed too. A deleted *saved* reading is taken out
of the sensor like a rejected one: the sensor goes back to the reading before it,
and the Energy statistics are corrected.

What the built-in reader learned from the photo is kept. If the reading was a
misread, **Correct** it first (so the reader unlearns the mistake), then delete it.
To keep a record of a wrong photo instead, **Reject** it: it stays in History,
marked *Rejected*.

## Getting started checklist

Until the profile is fully set up, the Meter tab shows a checklist: take a first
photo, calibrate, confirm readings until every digit 0–9 has been seen. Each step
links to the place where it's done. It disappears once everything is done.

## Meter · Photos · Reminders

At the bottom of the Meter tab (administrators):

- **Change meter**: enter the new serial number and choose *Same model* or
  *Different model* (administrators only). See [Configuration](configuration.md#meter-replacement).
- **Send a test reminder**: sends the reminder now, to check the notify services.
- **Photo folder**: where photos are kept; choose a media folder and a subfolder
  and press **Move photos here**. See [Configuration](configuration.md#photo-folder).
