# Gas Meter Reader for Home Assistant

Turns photos of a mechanical gas meter into a Home Assistant gas sensor that works with the Energy dashboard.

You take a photo of the meter. The integration files the photo away, reads the counter and the meter's serial number with an AI model, and updates `sensor.<profile>_gas_reading` (m³, `total_increasing`). It also reminds you when it is time for the next photo.

## Features

- **Upload from your phone** in the *Gas meter* sidebar page. It opens the camera directly on a phone.
- **Readings and meter id from the photo.** The photo is read by Home Assistant's [AI Task](https://www.home-assistant.io/integrations/ai_task/) with whichever AI integration you use: OpenAI, Google Gemini, Anthropic, Ollama and others. Without an AI Task you type the reading, and the photo is still archived.
- **Photos renamed and filed**, for example
  `/media/gas_meter_reader/<house id>/2026/2026-12/2026-12-26/2026-12-26_19-04-11_<meter id>.jpg`.
  The time comes from the photo's EXIF data when present, and the meter id is the one read from the photo.
- **Profiles.** Each profile is one house gas id (your gas account number) with its current meter id. Several houses mean several profiles.
- **Meter replacement.** When a photo shows a different meter id, the reading waits for you to confirm the new meter (or switches automatically, if you turn that on). You can also change the meter id in the options, the panel or a service. The history of meters is kept.
- **Sanity checks.** A reading lower than the last one, or a jump above *Most gas expected per day*, is held for review instead of going into your statistics.
- **Reminders** when the last photo is older than N days, at a set time, repeated every N days until you upload. They go to Home Assistant notifications and/or any `notify.*` services, for example the mobile app. Tapping the notification opens the panel.
- **Calibration.** Draw boxes over the counter digits and the serial number, set the rotation and the digit counts, and test on the last photo. Only the close-ups go to the model, which makes reading more accurate.
- **Inbox folder.** Photos dropped into `<photo folder>/<house id>/inbox` are read automatically. You can drop them with *Media → My media → Upload*, Samba, Syncthing, a Telegram automation and so on.

## Install

1. In HACS, open *⋮ → Custom repositories*, add this repository with the *Integration* category, and install **Gas Meter Reader**.
2. Restart Home Assistant.
3. Set up an AI integration that supports AI Task and image attachments, for example *OpenAI Conversation*, *Google Generative AI*, *Anthropic* or *Ollama* with a vision model.
4. Go to *Settings → Devices & services → Add integration → Gas Meter Reader*. Enter:
   - **House gas id**: your gas account or personal account number. It names the photo folder and must be unique per profile.
   - **Meter id**: the serial number printed on the meter.
   - **AI Task entity**: optional.
5. Open **Gas meter** in the sidebar, take the first photo, then open **Calibrate** to draw the two regions.

Requires Home Assistant 2025.8 or newer.

## Options

| Option | Default | |
|---|---|---|
| Installed meter id | — | Change it when the meter is replaced. |
| AI Task entity | — | Empty means manual mode. |
| Photo folder | `<media>/gas_meter_reader` | Must be inside a media folder so that the AI Task can read the photos. Changing it does not move old photos. |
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
- The reading history is kept in `.storage/gas_meter_reader.<entry id>`. The photos stay in the photo folder.

## Development

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```
