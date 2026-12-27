# Installation

## Requirements

- Home Assistant **2025.8** or newer.
- [HACS](https://hacs.xyz/) installed.
- For the AI engine only: an AI Task integration that accepts images (for example
  OpenAI, Google Generative AI, Anthropic or a local Ollama vision model).
  The built-in and manual engines need nothing else.

## Install with HACS

1. In HACS open the menu (⋮), choose **Custom repositories**, paste the GitHub
   address of this repository and choose the type **Integration**.
2. Search for **Gas Meter Reader** in HACS and download it.
3. Restart Home Assistant.

To install by hand instead, copy `custom_components/gas_meter_reader` into the
`custom_components` folder of your Home Assistant configuration and restart.

## Create a profile

**Settings → Devices & services → Add integration → Gas Meter Reader.**

| Field | What to enter |
|---|---|
| Profile name | Anything, e.g. `Home`. It names the device and its entities (`sensor.home_gas_reading`). |
| House gas id | Your gas account or personal account number from the bill, e.g. `1234567890`. One profile per house id. Photos are kept in a folder named after it. |
| Meter id | The serial number printed on the meter, e.g. `M12345678`. Letters and digits only; spaces and dashes are dropped. |
| How photos are read | **Built-in** (recommended), **AI Task** or **Manual**. See [Reading engines](engines.md). |
| AI Task entity | Only for the AI engine. |
| Photo folder | Where photos are kept. The default is fine; see [Photo folder](configuration.md#photo-folder) for a NAS or another place. |

Each profile becomes a device with its own sensors, and the **Gas meter** panel
appears in the sidebar.

## First steps after installing

With the built-in engine:

1. Open **Gas meter** in the sidebar. A *Getting started* checklist shows what's left.
2. Take one sharp photo of the meter, straight on, and open **Calibrate**: draw a
   box around the drums and set the digit counts. See [Calibration](calibration.md).
3. Type the reading of that photo and confirm it. Each confirmed photo teaches the
   reader the digits it shows.
4. After a few confirmed photos with different digits, new photos are read on their own.

With the AI engine you can skip calibration. A box around the counter still helps
the AI on photos with a lot of background.

## Add the gas to the Energy dashboard

**Settings → Dashboards → Energy → Gas consumption → Add gas source**, and choose
the profile's **Gas reading** sensor. It is a `total_increasing` sensor in m³, so
Home Assistant computes consumption per hour, day and month from it.

Since you take photos occasionally, all consumption between two photos lands in the
hour the second photo was saved. The monthly totals are right; daily bars are only
as fine as your photos.

## Updating

HACS shows updates. After an update, restart Home Assistant and reload the panel
page in the browser (or the app) so the new panel script is loaded. Nothing you
taught the built-in reader is lost by an update.

## Removing

Delete the integration in Devices & services. The learned digits in
`.storage/gas_meter_reader/<entry id>/` are deleted with it. Photos stay in the
media folder until you delete them yourself.
