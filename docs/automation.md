# Entities, services and automations

## Entities

Each profile is a device named after it. With the profile name `Home`:

| Entity | State | Attributes |
|---|---|---|
| `sensor.home_gas_reading` | Last saved reading, m³. Device class `gas`, state class `total_increasing`, so it can be added to the Energy dashboard. | `meter_id`, `taken_at`, `photo` (path below the photo folder), `manual`, `record_id` |
| `sensor.home_reading_status` | Status of the latest photo: `ok`, `needs_review`, `meter_mismatch`, `ocr_failed`, `awaiting_manual`, `rejected` | `reasons`, `value_read`, `pending_reviews` |
| `sensor.home_last_photo` | Time of the latest photo (timestamp) | `photo`, `next_reminder_due` |
| `sensor.home_meter_id` | Installed meter id (diagnostic) | |
| `image.home_meter_photo` | The latest photo | |

The reading sensor only changes when a reading is **saved**: automatically, or
when you confirm or correct one. A reading waiting for review leaves it unchanged.
Its value is the saved reading with the latest photo time, so adding an older
reading later doesn't move the sensor backwards.

## Actions (services)

All take `config_entry_id`: the profile, chosen from a list in the UI.

### `gas_meter_reader.process_photo`

Reads a photo that is already on the Home Assistant machine.

| Field | |
|---|---|
| `file_path` | Absolute path, e.g. `/media/uploads/meter.jpg`. Must be in a media folder or in `allowlist_external_dirs`. JPEG, PNG or WebP. |
| `delete_source` | Delete the original once it's filed. Default `false`. |

Returns the new record (status, value, reasons), so an automation can use the
result with `response_variable`.

### `gas_meter_reader.set_reading`

Saves a reading typed somewhere else (a dashboard input, a voice assistant).

| Field | |
|---|---|
| `reading` | The value as on the counter, e.g. `"06005.592"` or `"6005,592"`. |
| `record_id` | Optional: confirm or correct this pending or saved reading instead of adding a new one. |
| `taken_at` | Optional: when the counter showed it. Default: now. |

### `gas_meter_reader.set_meter_id`

Records a meter replacement. `meter_id` is the new serial number; `same_model`
(default `true`) keeps the learned digits; `false` forgets them and asks for a
new calibration.

### `gas_meter_reader.send_reminder`

Sends the reminder now, whatever the schedule.

## The inbox folder

Every profile has an inbox: `<photo folder>/<house id>/inbox`. Photos dropped
there are picked up within a minute, read, filed in the dated folders and removed
from the inbox. Any way of putting a file there works: *Media → Upload*, Samba,
Syncthing, a phone app that syncs a folder.

## Examples

### Read a photo another integration saved, and report the result

The trigger depends on where the photo comes from (a chat bot, a camera
snapshot, a file watcher); here an event that carries the file path. The
`config_entry_id` is in the URL when you open the profile in Devices & services,
or pick the profile in the action editor's UI.

```yaml
automation:
  - alias: "Gas meter photo received"
    triggers:
      - trigger: event
        event_type: my_meter_photo_saved        # replace with your trigger
    actions:
      - action: gas_meter_reader.process_photo
        data:
          config_entry_id: 0123456789abcdef0123456789abcdef
          file_path: "{{ trigger.event.data.path }}"
          delete_source: true
        response_variable: result
      - action: notify.mobile_app_phone
        data:
          message: >-
            {{ 'Gas saved: ' ~ result.value ~ ' m³' if result.status == 'ok'
               else 'Check the gas reading: ' ~ result.reasons | join(', ') }}
```

### Tell me when a reading needs a look

```yaml
automation:
  - alias: "Gas reading needs review"
    triggers:
      - trigger: state
        entity_id: sensor.home_reading_status
        to: ["needs_review", "meter_mismatch", "ocr_failed", "awaiting_manual"]
    actions:
      - action: notify.mobile_app_phone
        data:
          title: "Gas meter"
          message: "{{ state_attr('sensor.home_reading_status', 'reasons') | join('; ') }}"
          data:
            url: /gas-meter-reader
```

### Monthly gas use on a dashboard

The Energy dashboard already shows it. For a card of your own, use a
[Utility Meter](https://www.home-assistant.io/integrations/utility_meter/) helper
with `sensor.home_gas_reading` as input and a monthly cycle, or a statistics graph
card with the *change* stat type.

## Panel and API

The panel at `/gas-meter-reader` talks to Home Assistant over websocket commands
and three HTTP endpoints. They're described in [Architecture](architecture.md),
for anyone who wants to build their own UI.
