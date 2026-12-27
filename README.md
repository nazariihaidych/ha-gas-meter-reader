# Gas Meter Reader for Home Assistant

Turns photos of a mechanical gas meter into a Home Assistant gas sensor that works with the Energy dashboard.

You take a photo of the meter, or just type the digits. The integration files the photo away, reads the counter **on your own Home Assistant** and updates `sensor.<profile>_gas_reading` (m³, `total_increasing`). It also reminds you when it is time for the next reading.

Full documentation: **[docs/](docs/README.md)**: installation, configuration, calibration, the reading engines, corrections and the Energy dashboard, automations, privacy, troubleshooting, and how the code works.

## Features

- **Photo or digits.** On the *Gas meter* sidebar page, choose 📷 *Photo* (opens the camera on a phone) or ⌨️ *Type digits* (no photo, optional date and time).
- **Three ways to read a photo**, chosen per profile:
  - **Built-in (default, private).** Reads on Home Assistant itself; photos never leave it, and nothing extra is installed. See [How the built-in reader works](#how-the-built-in-reader-works).
  - **AI Task.** Sends the photo to the [AI Task](https://www.home-assistant.io/integrations/ai_task/) integration you choose: OpenAI, Gemini, Anthropic, or Ollama for a local model. It also reads a new meter's serial number as text.
  - **Manual.** You type every reading; photos are still archived.
- **Photos renamed and filed**, for example
  `/media/gas_meter_reader/<house id>/2026/2026-12/2026-12-26/2026-12-26_19-04-11_<meter id>.jpg`.
  The time comes from the photo's EXIF data when present, and the meter id is the one read from the photo.
- **Profiles.** Each profile is one house gas id (your gas account number) with its current meter id. Several houses mean several profiles.
- **Deleting readings.** History is paged and shows how much space the photos take; nothing is deleted automatically. Administrators delete a reading, with or without its photo, and the sensor and Energy statistics follow.
- **Correcting a saved reading.** *✎ Correct* in History (or *Wrong? Correct it* under the last reading) changes or rejects a reading that was already saved. The built-in reader learns the corrected drums and forgets what it wrongly learned from that photo, and the Energy statistics are corrected for the time the wrong value was shown (once that hour's statistics are stored, within about two hours).
- **Meter replacement.** When a photo shows a different meter (a different id with AI Task; a serial-number area that no longer matches with the built-in reader), the reading waits for you to confirm the new meter (or switches automatically, if you turn that on). You can also change the meter id in the options, the panel or a service. The history of meters is kept.
- **Sanity checks.** A reading lower than the last one, or a jump above *Most gas expected per day*, is held for review instead of going into your statistics.
- **Reminders** when the last photo is older than N days, at a set time, repeated every N days until you upload. They go to Home Assistant notifications and/or any `notify.*` services, for example the mobile app. Tapping the notification opens the panel.
- **Calibration.** Draw boxes over the counter digits and the serial number, set the rotation and the digit counts, and test on the last photo. Only the close-ups go to the model, which makes reading more accurate.
- **Choose where photos go.** Pick any media folder, including a NAS added under *Settings → System → Storage → Network storage*, from the panel or when creating the profile. Existing photos move along.
- **Inbox folder.** Photos dropped into `<photo folder>/<house id>/inbox` are read automatically. You can drop them with *Media → My media → Upload*, Samba, Syncthing, a Telegram automation and so on.

## Using the panel

The **Gas meter** item in the sidebar works on a phone (Home Assistant app) and on a desktop:

- **Meter**: the last reading, readings waiting for you, and *Add a reading* (take a photo, choose one from the gallery, or type the digits). A *Getting started* card lists what is left to set up.
- **History**: every reading with its photo; tap a photo to enlarge it.
- **Calibrate** (administrators): straighten the photo, mark the counter and the meter id, save and test.
- **Help**: the full instructions inside the app.

## How the built-in reader works

1. **Calibrate once.** After the first photo, open *Calibrate*. Leave out a fine test wheel (often the last red wheel with a reflector) that is not a digit drum: on a Mesura AG4, for example, set 5 whole-number digits and 2 red digits. Set the number of black (whole-number) and red digits, then draw a box around all counter drums, including the red ones, and a box around the serial number. Yellow lines divide the reading box into one cell per drum; the enlarged strip under the photo shows whether each digit sits in the middle of its cell. On a phone, draw roughly and fine-tune with the move and width buttons; the photo zooms to the counter once a box is drawn. The photo you calibrate on becomes the **reference**.
   The photo is **straightened automatically** the first time you open *Calibrate*, so the counter runs level and each drum fits its cell. Fine-tune it with the *Tilt* slider (±15°), or press *Straighten automatically* after drawing a rough reading box: it then looks only at the counter. Boxes you already drew follow the meter when the tilt changes.
   When you save, the reader checks that the digits sit in the middle of their cells. If a divider cuts through a digit, or the number of whole or red digits is wrong, *Calibrate* says so. If confirmed photos later keep contradicting what it learned (two in a row), you get a notification and a "Check the calibration" card; saving a corrected calibration clears it and learns again from your confirmed photos.
2. **Alignment.** Each new photo is lined up with the reference. It handles differences in position, tilt (about ±6°) and distance: from about three times further away to 2.6 times closer than the calibration photo. On real photos of a Mesura AG4 taken from 0.6× to 1.4× of the calibration distance, every reading was correct once the reader had learned the digits. The digits must stay sharp, so don't shoot from too far away.
3. **Learning.** It does not ship a pretrained model. It learns what each digit looks like **on your meter** from the readings you confirm or correct. Until it has seen all ten digits (usually 3–6 photos), every reading is a suggestion you confirm with one tap. After that, clear readings are accepted on their own.
4. **Turning drums.** A drum between two numbers is resolved from the drum to its right. Anything unclear is held for review with the best guess filled in.
5. **Meter check.** The serial-number area is compared with that of the current meter. If it looks different, you are asked whether the meter was replaced, and you type the new id once.

### When the meter is replaced

Record the new meter: either confirm a photo flagged as a different meter (*New meter, same model* or *New meter, different model*), or use *Meter · Photos · Reminders → Change meter* on the page or the `set_meter_id` service (`same_model`).

- **Same model, same place.** Nothing to do. The first photo of the new meter that lines up clearly with the calibration takes it over, and the learned digits are kept. If you have no photo yet, *Same model, same place: keep calibration* on the banner does it.
- **Different model.** The learned digits are dropped and a banner asks you to recalibrate. Take a photo of the new meter, press *Recalibrate on the latest photo*, draw the regions and save. It then re-learns from the new meter's confirmed photos only; old-meter photos are never used.

It uses only numpy and Pillow, which Home Assistant already ships. A 12 MP photo takes about half a second on a desktop and a few seconds on a Raspberry Pi. The learned data is in `.storage/gas_meter_reader/<entry id>/`; *Calibrate → Forget learned digits* starts over.

## Install

1. In HACS, open *⋮ → Custom repositories*, add this repository with the *Integration* category, and install **Gas Meter Reader**.
2. Restart Home Assistant.
3. Only for the AI Task engine: set up an AI integration that supports AI Task and image attachments.
4. Go to *Settings → Devices & services → Add integration → Gas Meter Reader*. Enter:
   - **House gas id**: your gas account or personal account number. It names the photo folder and must be unique per profile.
   - **Meter id**: the serial number printed on the meter.
   - **How photos are read**: *Built-in* (default), *AI Task* or *Manual*.
5. Open **Gas meter** in the sidebar, take the first photo, then open **Calibrate** to draw the two regions. With the built-in reader, confirm the first few readings so it can learn.

Requires Home Assistant 2025.8 or newer.

## Options

| Option | Default | |
|---|---|---|
| Installed meter id | — | Change it when the meter is replaced. |
| How photos are read | Built-in | Built-in / AI Task / Manual |
| AI Task entity | — | Only for the AI Task engine. |
| Photo folder | `<media>/gas_meter_reader` | A media folder (a NAS added as network storage for Media works), or a folder in `allowlist_external_dirs` except with the AI Task. Changing it, here or on the panel, moves the existing photos. |
| Use the time stored in the photo | on | Falls back to upload time if the EXIF time is missing or implausible. |
| Switch to a new meter id automatically | off | |
| Most gas expected per day | 50 m³/day | Bigger jumps go to review. |
| Remind when last photo is older than | 30 days | |
| Reminder time / repeat every | 19:00 / 1 day | |
| Notify services | — | for example `notify.mobile_app_my_phone` |

## Entities

| Entity | |
|---|---|
| `sensor.*_gas_reading` | Last accepted reading, in m³. Add it in *Energy → Gas consumption*. |
| `sensor.*_meter_id` | Installed meter id, with the history of meters in its attributes. |
| `sensor.*_last_photo` | Time of the last photo, with the next reminder date in its attributes. |
| `sensor.*_reading_status` | `ok`, `needs_review`, `meter_mismatch`, `ocr_failed`, `awaiting_manual`, `rejected`. |
| `image.*_meter_photo` | Latest photo. |

## Services

- `gas_meter_reader.process_photo`: read a photo file. It must be in a media folder or in `allowlist_external_dirs`. It can delete the source and returns the result.
- `gas_meter_reader.set_reading`: enter a reading by hand, or correct a photo's reading with `record_id`.
- `gas_meter_reader.set_meter_id`: the meter was replaced.
- `gas_meter_reader.send_reminder`: send the reminder now.

Example: read photos that a Telegram bot saves.

```yaml
automation:
  - alias: Gas meter photo from Telegram
    triggers:
      - trigger: event
        event_type: telegram_attachment   # adapt to your setup
    actions:
      - action: gas_meter_reader.process_photo
        data:
          config_entry_id: !secret gas_meter_entry
          file_path: "{{ trigger.event.data.path }}"
          delete_source: true
```

## Notes

- Home Assistant records a sensor state at the moment it changes. A photo with an older EXIF time updates the sensor *now*. The photo's own time is kept in the sensor attributes and in the photo name.
- The reading history is kept in `.storage/gas_meter_reader.<entry id>`, with no limit. The photos stay in the photo folder.

## Development

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```
