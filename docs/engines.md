# Reading engines

Each profile reads photos one of three ways, chosen in the options. You can
switch at any time; readings already saved are kept.

| | Built-in | AI Task | Manual |
|---|---|---|---|
| Where the photo is read | On your Home Assistant | By the AI provider you configured | Not read; you type it |
| Photo leaves Home Assistant | Never | Yes, sent to the AI provider | Never |
| Setup | Calibrate once, confirm a few readings | Choose an AI Task entity | None |
| Reads on its own | After it has seen all ten digits | From the first photo | — |
| Reads the serial number | No; compares its image | Yes, as text | — |
| Extra cost | None | Per photo, by the provider | None |
| Needs | numpy, Pillow (shipped with Home Assistant) | An AI Task integration with image input | — |

## Built-in (`local`)

Recommended. The reader compares each drum with the images of digits it learned
from *your* meter, so it doesn't need a model trained on thousands of meters and
works offline.

What to expect:

1. **First photo**: nothing learned yet. You calibrate and type the reading.
2. **Next few photos**: it reads what it can; any drum showing a digit it hasn't
   seen yet makes the reading wait for you. Each confirmation teaches it more.
3. **All digits 0–9 seen**: clear readings are saved automatically. Typically after
   5–10 photos, depending on how many different digits your readings show. The
   red fraction drums change every time, so they teach most digits quickly.
4. **Later**: it keeps learning from every confirmed photo, so different light,
   distance and angle are handled better and better.

A reading is held for you when the counter isn't found, a drum is unclear, a digit
was never seen, the meter looks different, or the value fails the checks below.

Details of how it works: [How the built-in reader works](built-in-reader.md).

## AI Task (`ai_task`)

Uses Home Assistant's [AI Task](https://www.home-assistant.io/integrations/ai_task/)
integration: any provider set up there that accepts images. The integration sends:

- if a reading box is drawn, a close-up of that area, and if a meter id box is
  drawn, a close-up of the serial number. The photo is rotated and straightened as
  calibrated, and the boxes are cut at the same place in the frame as on the
  calibration photo (they don't follow the counter like the built-in reader does);
- the whole photo, unless both boxes are drawn;
- instructions with the number of whole and fraction digits, how to treat a drum
  caught between two numbers, and the expected meter id.

It asks for structured data: the whole and fraction digits, the meter id, whether
everything was readable and notes. The answer goes through the same checks as the
built-in reader. A wrong id on the photo is held as *Different meter?*, or switches
the meter automatically if you turned that on.

Choose a vision model that is good at reading digits. If readings are often a
digit off, draw a reading box in Calibrate: the close-up helps a lot. Since the
boxes are cut at a fixed place, frame your photos about the same way each time,
or draw only the reading box so the whole photo is sent as well.

The images are written to a temporary `.work` folder under the photo folder (it
must be in a media folder so the AI Task can load them) and deleted afterwards.

## Manual (`manual`)

Every photo waits as *Type the reading*. Useful if you only want the photo archive,
reminders and the Energy sensor, or don't want any automatic reading. You can also
type readings without a photo on the Meter tab with any engine.

## Checks on every reading

Whatever the engine, a new reading is compared with the last saved reading **of
the same meter** taken before it:

- **Lower than the previous one**: held. Usually a misread drum, sometimes a
  replaced meter.
- **More gas per day than "Most gas expected per day"**: held. The time between
  the two photos is counted, at least one hour.
- **Unreadable or unsure digits**: held with the engine's best guess filled in.
- **Different meter**: held as *Different meter?*.

Held readings don't change the sensor until you confirm them.
