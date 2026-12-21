# Sauti

Type text, hear it in your own voice. Everything runs on this Mac: your
recordings and the audio it makes never leave it.

## Setup (once)

Needs a Mac with Apple Silicon (M1 or newer) and Python 3.11 to 3.13.

```bash
git clone https://github.com/elijahtenta/sauti ~/sauti
bash ~/sauti/setup.sh
```

This makes a private Python environment in this folder, installs the speech
library and the window part, downloads the voice model once, and adds two ways
to open it:

- **Sauti.app** in `~/Applications` (open it from Spotlight)
- the **`sauti`** terminal command in `~/.local/bin`

## Use it

1. Open **Sauti**. It opens in its own window. No browser is used.
2. Under **Your voice**, press **Record**, read the short script, press **Stop**,
   listen back, then **Save**. Allow the microphone when macOS asks.
3. Type text under **Say something** and press **Speak** (or Cmd+Enter).

From the terminal:

```bash
sauti "This is me, without saying a word."
sauti "Read this calmly." --style calm
sauti "Save this one." --out ~/Desktop/intro.m4a --no-play
pbpaste | sauti -            # speak whatever is on the clipboard
sauti add hyped take.wav     # add a recording you already have
sauti styles
```

## Making it sound the way you want

The clone copies the recording, tone and energy included. So:

- **Record a style for each way you want to sound** (normal, calm, hyped).
  Read the script in that tone. Pick the style before you press Speak.
- **Expressiveness**: higher is more animated, lower is flatter.
- **Pacing**: lower is slower and more deliberate.
- **Variation**: higher gives more varied takes. Press Speak again for a new take.

Tips for a good recording: a quiet room, the mic about a hand away, 10 to 15
seconds, no music or other voices, and speak the way you normally do.

## Keeping your clips

Every clip is saved on the Mac in `~/Documents/Sauti/outputs/` as a WAV (full
quality) and an M4A (small, plays on any phone). In the app, each clip has
**Show in Finder** and download links.

Getting clips onto a phone:

- **iPhone, automatic**: tick "Also save each clip to iCloud Drive" in the app.
  Clips then appear in the Files app under iCloud Drive, Sauti. This is off
  until you turn it on, because it puts the clips in your iCloud.
- **iPhone, one at a time**: Show in Finder, right-click the clip, Share, AirDrop.
- **Android**: not built in yet. Copy the M4A over by cable or your usual way.

Sauti itself runs on the Mac. The phone gets the finished clips, not the app.

## Logo

The logo, a white talking figure on black, is in `sauti/web/` as `logo.svg` and `logo.png`.
Setup turns it into the app's icon.

## Where things live

- Recordings, audio and settings: `~/Documents/Sauti/`
- Settings file: `~/Documents/Sauti/settings.json` (model, language, sliders)
- Log: `~/Library/Logs/Sauti.log`

Sauti runs in its own window and quits when you close it. Its page is served
only to that window, on this Mac (127.0.0.1).

To update after a change:

```bash
cd ~/sauti && git pull && bash setup.sh
```

## Other languages

The default model is English. Chatterbox also has multilingual checkpoints that
cover Swahili among others. To try one, set `"model"` to a multilingual
Chatterbox MLX checkpoint and `"language"` to its code (for example `"sw"`) in
`settings.json`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests use a stand-in tone generator, so they run anywhere without the model.

## Only clone your own voice

This tool is for your own voice. Do not clone anyone else's voice without their
clear permission.

## Remove it

Delete this folder, `~/Applications/Sauti.app`, `~/.local/bin/sauti` and,
if you want the recordings gone too, `~/Documents/Sauti`.
