# Gas Meter Reader documentation

Gas Meter Reader is a Home Assistant integration, installed with HACS, that turns
photos of a mechanical gas meter into a gas sensor for the Energy dashboard. You
photograph the meter with your phone, the integration reads the drums, checks the
result against the previous reading and keeps the photo in a dated folder.

It is built for meters that can't be connected: a drum counter in a cellar or a
box outside, with no pulse output and no smart module. A photo once a month (or
once a week) is enough to see how much gas the house uses.

## What it does

| | |
|---|---|
| **Three ways to read** | A built-in reader that runs on Home Assistant itself (no photo leaves it), any AI Task integration, or typing the digits by hand. |
| **Learns your meter** | The built-in reader learns the digit images of *your* meter from the readings you confirm. After a handful of photos it reads on its own. |
| **Checks every reading** | A reading lower than the last one, or more gas per day than you'd expect, is held for you to confirm instead of going into the statistics. |
| **Meter replacement** | Profiles are kept per house (gas account) and meter serial number. A new meter is recorded, and history stays with the old one. |
| **Correction** | Any saved reading can be corrected or rejected later. The reader relearns and the Energy statistics are fixed. |
| **Reminders** | A notification when the last photo is older than you want, repeated until you take one. |
| **Photo archive** | Photos are stored as `house/YYYY/YYYY-MM/YYYY-MM-DD/…jpg` in a media folder, so they are browsable in Media. |
| **Mobile panel** | A sidebar panel made for the phone: take a photo, confirm, correct, calibrate, read the help. |

## Contents

For people using it:

1. [Installation](installation.md): HACS, first profile, Energy dashboard.
2. [Configuration](configuration.md): every setting of a profile, and what it changes.
3. [Using the panel](panel.md): taking photos, confirming, correcting, history.
4. [Calibration](calibration.md): teaching the built-in reader where the drums are.
5. [Reading engines](engines.md): built-in, AI Task and manual compared.
6. [Corrections and the Energy dashboard](energy.md): what happens when a saved reading was wrong.
7. [Entities, services and automations](automation.md): sensors, actions, examples.
8. [Storage and privacy](storage-and-privacy.md): what is stored where, and what leaves Home Assistant.
9. [Troubleshooting](troubleshooting.md): common problems and how to fix them.

For people changing the code:

10. [How the built-in reader works](built-in-reader.md): alignment, digit matching and learning, in detail.
11. [Architecture](architecture.md): modules, data model, websocket and HTTP API, tests, releases.
