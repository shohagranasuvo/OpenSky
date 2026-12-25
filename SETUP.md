# Set up OpenSky on Ubuntu

These steps target **Ubuntu 26.04 LTS with GNOME, Wayland and Python 3.14**. Use Terminal inside your desktop session. Run the installer as your own user.

## 1. Install the system packages

```bash
sudo apt update
sudo apt install git curl pulseaudio-utils python3-venv python3-gi python3-pil \
  gir1.2-gtk-4.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-gstreamer-1.0 gstreamer1.0-plugins-base \
  gstreamer1.0-x gstreamer1.0-pipewire xdg-desktop-portal-gnome \
  libglib2.0-bin dbus-daemon libnotify-bin tesseract-ocr \
  tesseract-ocr-eng fonts-dejavu-core
```

## 2. Connect Codex for text and AI tasks

Install the [Codex CLI](https://developers.openai.com/codex/cli/) and sign in. Check the account from the same user account that will run OpenSky.

```bash
codex --version
codex login
codex login status
```

The background runner was tested with Codex CLI 0.180.0. Built-in voice commands work without Codex.

## 3. Download and install

```bash
git clone https://github.com/shohagranasuvo/OpenSky.git
cd OpenSky
./install.sh
```

Keep this folder in place. The installer creates a virtual environment, downloads approximately 183 MiB of speech models, checks their hashes, runs tests and registers the launcher and **Ctrl+Alt+X** shortcut. It checks input device access without changing device permissions.

The takeover guard needs read access to the physical input devices detected on your machine. It polls for activity without reading keys or pointer coordinates. That permission is sensitive because other programs with the same access could read keystrokes. If the check fails, ask your administrator about device access before continuing.

## 4. Open the app

Press **Super**, search for **OpenSky** and launch it. You can also run these commands in the project folder.

```bash
./OpenSky --check
./OpenSky
```

![OpenSky home](docs/images/home.png)

Type directly, choose **Connect desktop** to set up screen access, or click **Set up voice** for voice permissions. Follow the [first task walkthrough](README.md#first-task).

## Extra modes

On x86-64 Linux, run these commands from the OpenSky checkout as your regular user.

```bash
./install-engine.sh
./OpenSky --engine --version
```

The installer downloads the Freefall v0.3.1 Linux AppImage, verifies its SHA-256 checksum and extracts it into the user's data folder under `opensky-engines/freefall-v0.3.1`. The download is about 74 MiB. The extracted runtime needs about 290 MiB. It runs without a FUSE mount. If you already downloaded the official AppImage, pass its path to the script instead.

1. Pick **Offline demo** and click **Run offline demo** to verify the runtime.
2. Try **Guide**. Leave **ChatGPT** and **Default model** selected if you already signed in to Codex. Other providers require an available local model or credentials configured in the app's environment. Enter just the model name, such as `gemma3` for Ollama. The provider may charge for requests.
3. For **Background**, start the target application and enter its process name or `pid:1234`, replacing 1234 with its actual process ID. Choose that same window when Ubuntu asks. Background requires AT-SPI accessibility support. Guide and Dry Run can optionally use this private window selection.
4. Check the recipient named by the Linux client and choose **Allow & remember** or **Stop**. Stop also cancels a running job. Drive's pause and resume controls do not apply to these modes.

The optional CLI is available through `./OpenSky --engine --help`. Some upstream CLI commands are platform specific. Use the GTK controls for Linux desktop interaction.

## Multilingual dictation

```bash
.venv/bin/python -I install-languages.py
```

This downloads and verifies the multilingual Whisper base model (about 141 MiB). Click the microphone, choose Bengali, Hindi, Spanish, French, German, Portuguese, Italian, Arabic, Chinese, Japanese, Korean or Russian and start the microphone. Wait for **Mic on**, speak and review the text. It does not run until you submit it. English dictation uses the included English model. Local English commands continue to work without this download.

## Try voice control

1. Choose **Drive → Set up voice → English commands**. Pick your microphone, then **Desktop + microphone**. Leave the mouse and keyboard still.
2. Wait for **Listening…** in the top bar. Say **open calculator**. The built-in shortcut should run without a wake word.
3. Try **open Brave and play YouTube**. For a custom request, wait for the preview and say **confirm** or **cancel** within 20 seconds. Review the transcript carefully. Audio from nearby people or speakers can trigger commands.
4. To change direction, say **actually, open Facebook**. Wait for **Confirm switch** and say **confirm**. Say **stop** to end control.

## Online speech recognition

Use **Online voice** in Drive or the microphone menu in Guide, Dry Run or Background. Select transcription or English translation, then click **Start online**. This uses the installed Codex app server and requires an audio-capable model on your account. OpenSky selects an available audio model automatically. The online path was tested with Codex CLI 0.180.0 signed in through ChatGPT. Your account and network must support it.

In Drive, confirm the preview by voice or edit it and click **Run task**. If you miss the 20-second window, check the text box and press Enter. In the other modes, review and send the transcription as a typed task. To submit another clip, start online voice again. Commands during execution, including **stop**, still use local English recognition.

## Remembering permissions

After the first approval, the GTK app reuses the Drive connection and requests a replacement token from Ubuntu each time it reconnects. It never retries a declined dialog automatically. The standalone MCP server and connection checker keep their original, temporary behavior.

- To stop now, use **End sharing** or **Ctrl+Alt+X**.
- To remove remembered permissions, stop the task and choose the settings icon → **Forget permissions**. This clears OpenSky's local state, not the separate standalone Freefall app.
- The private state folder is `$XDG_STATE_HOME/opensky-access` or `~/.local/state/opensky-access`. Keep it private. Never share or commit its contents.
- The microphone is separate. Selecting a microphone starts listening only when you explicitly start voice control or dictation.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Desktop approval unavailable | Close any older OpenSky window. Launch the updated GTK app, choose a desktop mode and approve Ubuntu’s screen picker. A declined request does not run. |
| No screen picker | Check that you are in a GNOME Wayland desktop session. Run `./OpenSky --check`. Run `.venv/bin/python -I check_connection.py` to request a temporary screen connection, report its size and close it without sending input. |
| Microphone unavailable | Check Ubuntu Settings → Sound, unmute the desired input and refresh the device list. Use Desktop only if you prefer text. |
| Online voice unavailable | Check your connection and Codex sign-in. If the account lists no audio model, use local speech or text input. |
| Very low input or wrong microphone | Select the digital microphone or headset in OpenSky and check the level in Ubuntu Settings → Sound. Playback monitors and unplugged ports are excluded. |
| No blue icon | Install the AppIndicator package from step 1. Enable Ubuntu AppIndicators in Extensions and restart OpenSky. Other desktops may show only the icon. |
| Voice works but an AI task fails | Check `codex login status` and your connection. Confirm the transcript before the timeout. |
| OpenSky pauses immediately | Let go of the mouse and keyboard after accepting the dialog. Select Resume when ready. |
| Existing command or shortcut conflict | Check where `command -v opensky` points and review GNOME keyboard shortcuts. Update the original checkout instead of overwriting another installation. |

## Update an existing Git checkout

Close OpenSky. From the folder where you originally installed it, run the following commands. Save local changes first.

```bash
git pull --ff-only
./install.sh
```

## Verify the installation

From the checkout, run these tests without opening your microphone or sharing your actual desktop.

```bash
# Optional: install flite to run synthesized speech tests too.
for suite in test_setup.py test_live.py test_stream.py test_voice.py test_background.py test_redirect.py test_access.py test_engine.py test_permissions.py test_context.py test_speech.py test_online.py; do
  .venv/bin/python -I "$suite" || break
done
```

The tests use simulated desktop input and generated frames. The offline demo test skips when the extra runtime is absent. The Linux client was exercised with simulated frames and ChatGPT. Real application accessibility actions, third-party provider accounts and spoken multilingual accuracy have not been verified. A real Codex run also verified observation and an F5 keypress against a simulated screen. A real browser match and speech recognition during video playback were not tested.

## Remove OpenSky

Use **Forget permissions** before closing the app. Check that the launchers below belong to this checkout. From the project folder, remove the shortcut only if no other integration uses it.

```bash
.venv/bin/python -I interrupt.py remove
rm -f "$HOME/.local/bin/OpenSky" "$HOME/.local/bin/opensky" "$HOME/.local/bin/freeSky"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/opensky.desktop"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/opensky.svg"
```

If you manually registered the optional MCP server, remove your registration with `codex mcp remove ubuntu_desktop`. The checkout and downloaded models remain in your project folder.

The optional runtime lives in `${XDG_DATA_HOME:-$HOME/.local/share}/opensky-engines/freefall-v0.3.1`. Remove that version directory if no other checkout uses it. The additional speech model is `models/ggml-base.bin` inside the checkout.
