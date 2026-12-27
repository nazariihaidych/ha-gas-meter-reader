# Corrections and the Energy dashboard

## Why a wrong reading matters

The **Gas reading** sensor is `total_increasing`. Home Assistant's statistics don't
store your readings as such: every five minutes they add the *change* of the
sensor to a running sum, and the Energy dashboard draws that sum's growth per hour.

Say the meter showed 100 m³, a photo is misread as **105** at 09:12 and saved,
and you correct it to **103** at 11:47:

```
sensor   100 ──09:12──► 105 ───────────── 11:47──► 103
energy   +5 m³ bar at 09:00              −2 m³ bar at 11:00
```

The total is right in the end (+3), but the dashboard shows a false 5 m³ bar and a
negative bar later. With a drop larger than 10%, Home Assistant treats it as a
**meter reset** and starts a new cycle, which leaves the total wrong.

## What the integration does

When a saved reading is corrected or rejected, and the value that was the sensor's
state changes:

1. It looks up in the recorder's history **when the wrong value became the
   sensor's state** (t1) **and when it was replaced** (t2): by the correction, or
   by a later reading if you correct an older one.
2. It waits until the statistics of the hour containing t2 have been compiled.
   Adjusting earlier would be counted twice by the hours compiled afterwards.
   Home Assistant compiles an hour a few minutes after it ends, so this is at most
   about **2 hours**.
3. It applies the recorder's own sum adjustment, the same thing as *Developer tools
   → Statistics → Adjust sum*: `right − wrong` from t1 and back from t2, both
   rounded down to 5 minutes.

In the example: −2 m³ from 09:10 and +2 m³ from 11:45. The 09:00 bar becomes
3 m³, the 11:00 bar becomes 0, and the total doesn't change.

**Rejecting** or **deleting** a saved reading works the same way, with the
previous saved reading (by photo time) as the right value.

Pending fixes are stored with the profile, so a restart doesn't lose them. They
are checked every 10 minutes. The panel tells you when a fix is scheduled.

## When it isn't done automatically

| Case | What happens |
|---|---|
| The wrong value was never the sensor's state (you corrected an older reading, and a newer one was already shown) | Nothing to fix: the statistics never counted it. |
| The wrong value was shown for less than 5 minutes | Nothing to fix. |
| The change was more than 10% (counted as a meter reset) | You get a notification to fix the gas statistics yourself in **Developer tools → Statistics**. |
| The recorder isn't running | The panel says the statistics can't be corrected. |
| The wrong value is still the sensor's state after 3 days | The fix is dropped. This only happens if the correction never reached the sensor. |

## Correcting the reader at the same time

A correction also teaches the built-in reader: the drums you changed are learned
under the right digit and the wrong samples from that photo are removed, so the
same mistake doesn't come back. See
[How the built-in reader works](built-in-reader.md#learning-from-a-correction).
A correction that changes more than 3 drums is taken as a new value, not as a
misread, and doesn't teach the reader those drums.
