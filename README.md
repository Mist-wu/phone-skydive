# Skydive Phone

Control a paired iPhone from a Mac with voice, text or direct gestures. AirPlay supplies the picture. The Mac sends Bluetooth keyboard and pointer input through [Manina](https://github.com/Manina-AI/manina). Voice and text tasks use Skydive over WebRTC.

![Skydive Phone waiting for an AirPlay connection](docs/console.png)

This is an independent, experimental client. The remote interface can change and requires an eligible account with a local Codex ChatGPT sign-in. Manual gestures and direct typing work without a Skydive session.

## Set up on macOS

Use Python 3.12, [uv](https://docs.astral.sh/uv/), [Bun](https://bun.sh/) 1.4 or newer, Xcode Command Line Tools and a browser with microphone support. The device integration was tested on an iPhone 15 Pro Max. Other phones and pointer settings may need calibration.

### 1. Prepare the iPhone driver

If you already have a built Manina checkout with a confirmed default iPhone, skip to step 2. For a fresh setup, use the tested [Manina revision](https://github.com/Manina-AI/manina/tree/262c1679dd1bd5771cf3a916008187a3b5558019).

```sh
brew install cmake pkg-config openssl libplist
mkdir -p ~/Github
cd ~/Github
git clone https://github.com/Manina-AI/manina.git
cd manina
git checkout 262c1679dd1bd5771cf3a916008187a3b5558019
bun install
./native/build.sh
bun run dev iphone pair
```

Follow the [pairing instructions](https://github.com/Manina-AI/manina/blob/262c1679dd1bd5771cf3a916008187a3b5558019/docs/cli.md#pairing-an-iphone). Enable **AssistiveTouch** on the iPhone and finish the initial mirror check. The adapter uses the default phone named `main`. Close Manina before starting Skydive Phone so only one process controls Bluetooth.

### 2. Start the console

```sh
cd ~/Github
git clone https://github.com/Mist-wu/phone-skydive.git
cd phone-skydive
uv venv --python 3.12 .venv
uv pip sync requirements.txt
./control.py start
open http://127.0.0.1:8766/
```

If your Manina checkout is elsewhere, set `MANINA_ROOT` to its absolute path before starting. The default is `~/Github/manina`. The service also respects `CODEX_HOME`.

On the iPhone, choose **Control Center → Screen Mirroring → Skydive Phone**. Allow Bluetooth access on the Mac. Wait for both connection indicators to turn green.

## Use the console

- **Voice** starts a live session using the Mac microphone. Keep talking or send follow-up text. Switching tabs leaves the microphone and screen sharing active.
- **Run** or **⌘ Enter** starts a text task. Try “Open Calculator.”
- **Stop** or **Esc** ends a session. Actions already sent to the phone cannot be undone. Local mirroring continues.
- **Options** lets you require confirmation for each action, stop after one action or type directly into the focused iPhone field. It also shows the last five local actions and their execution times.

Click, hold, drag or scroll on the preview when idle. For navigation, hold **Control + Shift** and press **H** for Home, **A** for the app switcher, **B** for Back or **S** for Spotlight. The same modifiers with Enter or Backspace send those keys. Back uses an edge swipe and depends on the current app. Gestures are single-pointer.

### Privacy and shutdown

The console listens on `127.0.0.1:8766` without a login. Keep it local. **Run** and **Voice** send your phone screen and instructions to Skydive. Voice also sends microphone audio. Automatic actions are enabled by default. Pasting non-ASCII text uses Universal Clipboard and may replace your Mac clipboard.

The adapter reads the existing Manina pairing and keeps a separate receiver profile and socket in `~/Library/Application Support/SkydivePhone`. Keep pairing files and Codex credentials outside the repository. If a remote task fails, check your Codex sign-in and account access.

```sh
./control.py status
./control.py stop
```

Stopping the service disconnects Bluetooth and AirPlay. Start it again after changing server code or environment variables.

## Development

The Python service coordinates the WebRTC stream and translates actions. The Bun adapter validates the paired device and sends gestures. The browser uses plain HTML, CSS and JavaScript with no build step.

Run the checks from the repository root. The gesture suite uses the Manina driver library. Tests use synthetic frames and simulated devices, with no live phone or account connection.

```sh
.venv/bin/python -B -m unittest discover
bun test ./gestures.test.ts
node --test mic.test.cjs
node --check panel.js
```

## License

[MIT](LICENSE) covers the original code in this repository. Manina and its native helpers are separate dependencies distributed under [their own terms](https://github.com/Manina-AI/manina/blob/262c1679dd1bd5771cf3a916008187a3b5558019/LICENSE). This repository does not bundle them.
