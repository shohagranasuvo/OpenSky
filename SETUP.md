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

On KDE Plasma, Hyprland, Sway, XFCE and other desktops without GNOME Shell, add what the floating assistant draws with:

```bash
sudo apt install python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1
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

1. Choose **Drive → Set up voice → English commands**. Pick your microphone and select **Quick voice**. End any previous desktop sharing session first.
2. Wait for **Listening…**. Say **open calculator** or **open YouTube in Brave**. The app or site should open without a confirmation prompt. Quick voice works without Codex or a screen grant. Nearby voices and speaker audio can also trigger commands.
3. Say **actually, open Facebook** within 15 seconds to reuse Brave. Say **stop** to end listening.
4. For shortcuts or custom tasks, use **Desktop + microphone**. Leave the mouse and keyboard still during automation. For a custom task, review the preview and say **confirm** or **cancel** within 20 seconds.

## Online speech recognition

In Drive, press **F8** from the OpenSky home screen. Check the selected microphone and translation mode, then press **Enter** or choose **Start hands-free**. Choose **One request** for one task. Audio from spoken confirmations and follow-ups also goes to OpenAI. Guide, Dry Run and Background support one editable transcript through **Start online**. Online voice requires a network connection and an audio-capable model on your Codex account.

In hands-free mode, start speaking once **Listening…** appears. Pause briefly between requests. OpenSky listens even while it transcribes earlier clips and runs tasks. Recognized instructions start automatically in order. Nearby speech can also reach OpenAI and trigger actions. Voice input has no idle or total time limit. Keep each instruction under 18 seconds. Network and account limits apply.

Say **cancel** to discard waiting instructions and stop the current task, **clear memory** to forget recent context, or **stop listening** to end the session. **Ctrl+Alt+X** stops immediately. A screen lock, a change of microphone, an explicit pause or a sensitive action requiring review ends hands-free mode. Manual takeover cancels pending work and waits for a new instruction. Screen sharing still expires independently. A new desktop command can request access again.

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
| Scrolling does not move the page | Focus the page itself. OpenSky uses Page Down and Page Up. Some apps handle these keys differently, especially when a text field or menu has focus. Use Online voice or Desktop + microphone for scrolling. |
| Voice list shows no online models | Your ChatGPT plan offers no audio model. Pick an on-device Whisper model in **Voice**. Bangla needs Base, Small or larger. |
| On-device voice is slow | Choose the spoken language (English or বাংলা) next to the model, or a smaller model. Whisper Base English is the fastest. |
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
for suite in test_setup.py test_live.py test_stream.py test_voice.py test_background.py test_redirect.py test_access.py test_engine.py test_permissions.py test_context.py test_speech.py test_online.py test_models.py; do
  .venv/bin/python -I "$suite" || break
done
```

The tests use simulated desktop input and generated frames. The offline demo test skips when the extra runtime is absent. The Linux client was exercised with simulated frames and ChatGPT. Real application accessibility actions, third-party provider accounts and spoken multilingual accuracy have not been verified. A real Codex run also verified observation and an F5 keypress against a simulated screen. A real browser match and speech recognition during video playback were not tested.

## End-to-end benchmark

`bench/` runs real Drive tasks with your Codex account on a disposable headless GNOME desktop. It never touches your screen, documents or settings: every service on its private bus gets throwaway folders.

```bash
bench/isolated.sh bench/run_drive.py            # all cases
bench/isolated.sh bench/run_drive.py calc menu  # selected cases
bench/isolated.sh bench/run_drive.py --engine fast            # Fast Drive (Freefall brain)
```

Results, raw planner events and final screenshots go to `bench/results/`.

The app and the floating assistant have their own disposable-desktop checks:

```bash
bench/isolated.sh bench/lifecycle.py                 # launch, minimize, close to tray, quit, crash, relaunch
bench/isolated.sh bench/orb_check.py [light]         # the circle: every look, dragging, clicks, idle cost
bench/isolated.sh bench/ui_check.py [light]          # screenshots of the window and all settings
bench/isolated.sh bench/connection_check.py [light]  # accounts and keys in every state, made-up data
bench/isolated.sh bench/server_check.py              # a real Drive task planned by "your own server"
bench/isolated.sh bench/overlay_check.py             # pointer, Guide drawings, shortcuts, questions
bench/isolated.sh bench/overlay_check.py --fallback  # the window used on KDE, Hyprland, XFCE
bench/isolated.sh bench/overlay_e2e.py               # the real app with real Codex tasks
```

## Remove OpenSky

Use **Forget permissions** before closing the app. Check that the launchers below belong to this checkout. From the project folder, remove the shortcut only if no other integration uses it.

```bash
.venv/bin/python -I interrupt.py remove
rm -f "$HOME/.local/bin/OpenSky" "$HOME/.local/bin/opensky" "$HOME/.local/bin/freeSky"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/opensky.desktop"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/opensky.svg"
overlay/install-extension.sh remove
```

If you manually registered the optional MCP server, remove your registration with `codex mcp remove ubuntu_desktop`. The checkout and downloaded models remain in your project folder.

The optional runtime lives in `${XDG_DATA_HOME:-$HOME/.local/share}/opensky-engines/freefall-v0.3.1`. Remove that version directory if no other checkout uses it. The additional speech model is `models/ggml-base.bin` inside the checkout.
