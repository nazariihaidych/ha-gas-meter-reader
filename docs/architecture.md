# Architecture

For anyone changing the code. User-facing behaviour is described in the other pages.

## Layout

```
custom_components/gas_meter_reader/
├── __init__.py        setup: panel, static files, HTTP views, websocket, services; one profile per config entry
├── config_flow.py     create a profile (house id, meter id, engine); options flow
├── const.py           option keys, defaults, statuses, paths
├── manager.py         GasMeterProfile: records, the reading pipeline, learning, calibration,
│                      meter changes, reminders, inbox, Energy fixes. The heart of the integration.
├── local_reader.py    built-in reader: reference, alignment, digit model, learning (numpy + Pillow)
├── ocr.py             OcrResult, judge_reading (the checks), AI Task prompt and call, parse_manual_reading
├── energy.py          plan_fix: the Energy statistics fix, a pure function
├── photo.py           EXIF time, rotation, tilt, crops, region mapping, file names and folders
├── sensor.py          reading, status, last photo and meter id sensors
├── image.py           last photo image entity
├── entity.py          base entity: device info, unique ids, update signal
├── http.py            upload, photo and calibration image endpoints
├── websocket.py       panel API
├── services.py        process_photo, set_reading, set_meter_id, send_reminder
├── services.yaml, strings.json, translations/en.json
├── frontend/gas-meter-panel.js   the panel: one plain web component, no build step
└── brand/icon.png, icon@2x.png  integration icon
tests/                  pytest with pytest-homeassistant-custom-component
docs/                   this documentation
```

## Reading pipeline

`GasMeterProfile.async_process_photo(data, source, name)`; the panel upload, the
inbox and `process_photo` all end here.

```
bytes ─► photo.load_photo (EXIF time, orientation)
      ─► engine: local_reader.read  |  ocr.async_read_with_ai_task  |  none (manual)
      ─► OcrResult(value, raw_reading, readable, meter_id, meter_changed, errors, details)
      ─► _judge → ocr.judge_reading(previous saved reading of the same meter)
      ─► status: ok | needs_review | meter_mismatch | ocr_failed | awaiting_manual
      ─► photo stored as <house>/YYYY/YYYY-MM/YYYY-MM-DD/<time>_<meter>.jpg, record saved
      ─► status ok: _async_after_accept → _async_learn (built-in reader learns the digits)
      ─► _async_updated: dispatcher signal → entities and panel refresh
```

`async_resolve(record_id, value, accept_meter_id, reject, new_meter_id, same_model)`
confirms, corrects or rejects any record, pending or saved. For a saved record
whose value changes it also:

- `_corrected_drums`: compares `ocr.raw_reading` with the new value's drum digits;
  1–3 differing drums (`MAX_CORRECTED_DRUMS`) are passed to `LocalReader.learn(corrected=…)`;
- `_queue_energy_fix`: stores `{entity_id, wrong, right, since}` in
  `data["energy_fixes"]` and returns `energy_fix` (`scheduled`, `unavailable` or `none`).

`_async_energy_tick` runs every 10 minutes. It reads the sensor's history with
`recorder.history.state_changes_during_period`, calls `energy.plan_fix`, and when
the plan is due applies two `recorder.async_adjust_statistics` calls. See
[energy.md](energy.md) for the reasoning.

## Data model

Profile data is one `Store` per entry, `gas_meter_reader.<entry id>`:

```jsonc
{
  "calibration": {
    "rotation": 0, "tilt": 1.25,
    "regions": { "reading": {"x":0.31,"y":0.42,"w":0.38,"h":0.06}, "meter_id": null },
    "integer_digits": 5, "decimal_digits": 3, "meter_id_hint": ""
  },
  "records": [ {
    "id": "…", "taken_at": "…", "uploaded_at": "…", "resolved_at": "…",
    "source": "upload|inbox|service|manual", "original_name": "…",
    "meter_id": "M12345678", "detected_meter_id": "",
    "value": 1234.567, "manual": false, "path": "1234567890/2026/…jpg",
    "status": "ok", "reasons": [],
    "ocr": { "raw_reading": "01234567", "readable": true, "details": {…} }
  } ],
  "meters": [ {"meter_id": "M12345678", "since": "…"} ],
  "last_reminder": "…",
  "recalibrate_required": false,
  "learn_conflicts": 0, "fit_warning": false,
  "energy_fixes": [],
  "storage_root": "/media/gas_meter_reader"   // where the photos are; differs from the option → move
}
```

Regions are fractions (0–1) of the rotated and straightened photo. The sensor's
value is the `ok` record with the latest `taken_at` (`last_accepted`).

The built-in reader's state is in `.storage/gas_meter_reader/<entry id>/`:
`reference.npz` (anchor image, boxes, serial number image, the meter id it belongs
to) and `digits.npz` (28×44 uint8 samples and their labels).

## Websocket API

All commands are `gas_meter_reader/<name>` and take `entry_id` (except `profiles`).

| Command | Admin | Fields | Does |
|---|---|---|---|
| `profiles` | | | Summary of every profile: settings, last reading, pending records, calibration, learning state, reminder. |
| `history` | | `limit` (1–1000, default 100), `offset` | One page of records, newest first. The total is `readings` in `profiles`. |
| `manual_reading` | | `value`, `taken_at?` | Adds a typed reading. |
| `resolve` | for meter changes | `record_id`, `value?`, `reject?`, `accept_meter_id?`, `new_meter_id?`, `same_model?` | Confirm, correct or reject. Returns the record plus `energy_fix`. |
| `reprocess` | | `record_id`, `commit?` | Reads a stored photo again; with `commit` the record is updated. |
| `send_reminder` | | | Sends the reminder now. |
| `set_meter_id` | ✓ | `meter_id`, `same_model?` | Meter replacement. |
| `save_calibration` | ✓ | `record_id?`, `calibration` | Saves rotation, tilt, regions and digit counts; sets the reference. |
| `level` | ✓ | `record_id?`, `rotation`, `from_tilt?`, `to_tilt?`, `regions?` | Straightens automatically or by hand, and maps drawn boxes to the new tilt. |
| `learning` | ✓ | `action`: `relearn`, `forget`, `keep_calibration` | Manages the learned digits. |
| `delete` | ✓ | `record_id`, `delete_photo?` (default true) | Removes a record (and its photo); a saved one is taken out of the sensor with an Energy fix. Returns `photo_deleted`, `energy_fix`. |
| `usage` | | | `readings`, `photos`, `photo_bytes`, `data_bytes`, `storage_dir`. |
| `set_storage` | ✓ | `folder` | Changes the photo folder and moves this house's photos there. Returns `moved`, `left`, `storage_dir`. |

## HTTP endpoints

All require a Home Assistant login (bearer token or the frontend session).

| Method and path | |
|---|---|
| `POST /api/gas_meter_reader/upload/{entry_id}` | Multipart field `file`, JPEG/PNG/WebP, ≤ 15 MB. Returns the record. |
| `GET /api/gas_meter_reader/photo/{entry_id}/{record_id}` | The stored photo. |
| `GET /api/gas_meter_reader/calibration_image/{entry_id}?record_id=&rotation=&tilt=` | A photo rotated and straightened for the calibration editor. |

The panel script is served from `/gas_meter_reader_static/gas-meter-panel.js?v=<version>`;
the version in the URL busts the browser cache on updates.

## The panel

`frontend/gas-meter-panel.js` is one custom element (`gas-meter-reader-panel`)
with a shadow root, rendered from template strings. There's no framework and
no build step. It gets `hass` and `narrow` from Home Assistant, calls the
websocket commands with `hass.callWS` and the HTTP endpoints with
`hass.fetchWithAuth`, and re-renders on a `profiles` refresh. State that must
survive re-renders (typed drafts, the record being corrected, the open tab) is
kept on the element. Everything user-supplied is escaped with `esc()`.

## Tests

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest -q
```

| File | Covers |
|---|---|
| `tests/test_local_reader.py` | The built-in reader on synthetic meter photos (`tests/meter_images.py`): alignment over distance and angle, rolling drums, learning guards, corrections. |
| `tests/test_photo.py` | EXIF, rotation, tilt estimation, region mapping, file naming. |
| `tests/test_ocr.py` | `judge_reading`, the AI prompt and answer parsing, manual value parsing. |
| `tests/test_energy.py` | `plan_fix` windows, resets, waiting. |
| `tests/test_init.py` | The integration in a test Home Assistant: setup, uploads, websocket commands, services, permissions, reminders, meter changes, the Energy fix with a real recorder. |

Tests never use real meter photos: synthetic meters are drawn with Pillow. The
full suite takes about 1.5 minutes. `uvx ruff check custom_components tests` lints;
`node --check custom_components/gas_meter_reader/frontend/gas-meter-panel.js`
checks the panel's syntax.

CI (`.github/workflows/validate.yml`) runs HACS validation, hassfest and the
tests on every push.

## Releasing

1. Bump `version` in `manifest.json`.
2. Commit, tag `vX.Y.Z`, push the tag.
3. Create a GitHub release for the tag. HACS offers it to users.

## Conventions

- Only numpy (declared in `manifest.json`) and Pillow (shipped with Home Assistant)
  for image work. Nothing that needs compiling or a download at runtime.
- Blocking work (files, images) runs in the executor; never in the event loop.
- `manifest.json` must pass hassfest: no Pillow in `requirements`, sorted keys.
- `strings.json` and `translations/en.json` are kept identical; no HTML in them.
