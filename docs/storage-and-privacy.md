# Storage and privacy

## What leaves Home Assistant

| Engine | Sent outside |
|---|---|
| Built-in | Nothing. Photos are read on the Home Assistant machine. |
| Manual | Nothing. |
| AI Task | Each photo you add (close-ups and/or the whole photo, see [Reading engines](engines.md#ai-task-ai_task)) goes to the AI provider of the chosen AI Task entity, with instructions that include the digit counts and the meter id. Use a local model (e.g. Ollama) to keep that at home too. |

Reminders go to the notify services you choose (for the mobile app, through its
push service), with the profile name, the meter id and the date of the last photo.

The integration doesn't phone home, doesn't collect usage data and has no account.

## What is stored where

| What | Where | Notes |
|---|---|---|
| Photos | `<photo folder>/<house id>/YYYY/YYYY-MM/YYYY-MM-DD/YYYY-MM-DD_HH-MM-SS_<meter id>.jpg` | The photo folder defaults to `<media>/gas_meter_reader` and can be changed, e.g. to a NAS ([Photo folder](configuration.md#photo-folder)). Re-encoded as JPEG, at most 3000 px on the long side. Kept until you delete them, also after removing the integration. |
| Inbox | `<photo folder>/<house id>/inbox/` | Emptied as photos are read. |
| AI close-ups | `<photo folder>/.work/<entry id>/` | Temporary, deleted after each reading. |
| Readings, calibration, meter history, pending Energy fixes | `<config>/.storage/gas_meter_reader.<entry id>` | JSON. No limit: nothing is ever deleted automatically. About 1–2 KB per reading. |
| Learned digits and reference | `<config>/.storage/gas_meter_reader/<entry id>/reference.npz`, `digits.npz` | Small grey crops of the counter and the serial number area. Deleted when the integration entry is removed. |

Everything is included in Home Assistant backups (the media folder only if your
backup includes media).

A reading record keeps: id, value, photo time, upload time, how it arrived and
the original file name, meter id, the id read from the photo, the photo's path, status and reasons, whether it was typed by hand,
and what the engine read (digits and scores).

## How much space it takes

History shows the number of readings and photos, how much space the photos take
and the size of the reading data. A stored photo is typically 0.5–2 MB; one photo
a week is about 50–100 MB a year. Above 2 GB of photos or 5000 readings, History
suggests deleting readings you don't need or moving the photos to a NAS.

Nothing is deleted automatically. Administrators delete a reading with
**🗑 Delete** in History, with or without its photo file.

## Who can do what

The panel and its API use Home Assistant's own login. Any signed-in user can see
the readings and photos, add photos and readings, and confirm, correct or reject
them. Only **administrators** can:

- calibrate and straighten;
- change the meter id (in the panel, including when confirming a photo of a
  different meter, and in the options);
- forget or relearn the learned digits;
- delete readings and photos;
- change the photo folder.

Uploaded photos are limited to 15 MB and JPEG, PNG or WebP. The `process_photo`
action only reads files inside a media folder or `allowlist_external_dirs`.

## Personal data

The house id (gas account number) and the meter serial number are personal data.
They appear in folder and file names, entity attributes, reminder texts and, with
the AI engine, the instructions sent to the AI provider. Keep that in mind before
sharing screenshots, logs or the media folder.
