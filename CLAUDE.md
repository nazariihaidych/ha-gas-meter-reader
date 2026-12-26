# CLAUDE.md

Home Assistant custom integration `gas_meter_reader` (installed through HACS):
photos of a mechanical gas meter become a `total_increasing` gas sensor in m³ for
the Energy dashboard. Read [docs/README.md](docs/README.md) first; the
[architecture](docs/architecture.md) and [built-in reader](docs/built-in-reader.md)
pages explain the code.

## Commands

```bash
python3.13 -m venv .venv && .venv/bin/pip install -r requirements_test.txt   # once
.venv/bin/python -m pytest -q -p no:cacheprovider                            # all tests, ~1.5 min
.venv/bin/python -m pytest -q tests/test_local_reader.py -k scale            # a subset
uvx ruff check custom_components tests --select E,F,W,B,UP --ignore E501     # lint
node --check custom_components/gas_meter_reader/frontend/gas-meter-panel.js  # panel syntax
```

CI (`.github/workflows/validate.yml`) runs HACS validation, hassfest and pytest.

## Where things are

- `manager.py`: `GasMeterProfile`, one per config entry. Pipeline, resolve, learning,
  calibration, meter changes, reminders, inbox, Energy fixes. Most changes land here.
- `local_reader.py`: the built-in reader (alignment by FFT NCC, 28×44 digit
  samples, learning guards). Thresholds are named constants at the top.
- `ocr.py`: `judge_reading` (sanity checks), the AI Task prompt, value parsing.
- `energy.py`: pure `plan_fix` for correcting recorder statistics.
- `frontend/gas-meter-panel.js`: one plain web component; no build step, no framework.
- `websocket.py` / `http.py` / `services.py`: the API surface. Admin-only commands use
  `@websocket_api.require_admin`.

## Rules

- **Privacy is a feature.** The built-in and manual engines never send a photo
  anywhere; keep it that way. No telemetry, no runtime downloads.
- **Never commit real meter photos** or real house ids or meter serial numbers, in
  code, tests, docs or commit messages. Tests draw synthetic meters with Pillow
  (`tests/meter_images.py`); docs use made-up ids like `1234567890` and `M12345678`.
  Local experiments with real photos go under `.venv/` (gitignored).
- Image work uses only numpy (in `manifest.json` requirements) and Pillow (shipped
  with Home Assistant; must **not** be listed in requirements, or hassfest fails).
- Blocking work (files, numpy, Pillow) runs in the executor
  (`hass.async_add_executor_job`), never in the event loop.
- `strings.json` and `translations/en.json` stay identical. No HTML in them (hassfest).
- `manifest.json`: keys `domain`, `name` first, the rest sorted. Bump `version` for a
  release; the panel URL includes it to bust browser caches.
- Escape everything user-supplied in the panel with `esc()`. It must work on a
  390 px wide phone screen.
- A change of behaviour updates the panel's Help tab (`_renderHelp`), the README
  and the matching page in `docs/` together.
- The reader learns only from readings a person confirmed or that passed every
  guard. A change that lets wrong samples in is worse than a reading held for review.
- Add a test with every fix; reader changes need tests on synthetic photos at
  several distances and angles.

## Git

- Commits use the repository's local git identity; don't change it.
- Push, tag and publish releases only when asked.
