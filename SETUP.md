# Set up OpenSky on Ubuntu

These steps target **Ubuntu 26.04 LTS with GNOME, Wayland and Python 3.14**. Use Terminal inside your desktop session. Run the installer as your own user.

## 1. Install the system packages

```bash
sudo apt update
sudo apt install git pulseaudio-utils python3-venv python3-gi python3-pil \
  gir1.2-gtk-4.0 gir1.2-gstreamer-1.0 gstreamer1.0-plugins-base \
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

![OpenSky access options](docs/images/access.png)

Choose **Desktop only** for text or **Desktop + microphone** for voice. Select one screen in the Ubuntu dialog. Try “open calculator” or follow the [first task walkthrough](README.md#first-task).

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Desktop approval unavailable | Close any older OpenSky window. Launch the updated GTK app, choose a desktop mode and approve Ubuntu’s screen picker. A declined request does not run. |
| No screen picker | Check that you are in a GNOME Wayland desktop session. Run `./OpenSky --check`. Run `.venv/bin/python -I check_connection.py` to request a temporary screen connection, report its size and close it without sending input. |
| Microphone unavailable | Check Ubuntu Settings → Sound, unmute the desired input and refresh the device list. Use Desktop only if you prefer text. |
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
for suite in test_setup.py test_live.py test_stream.py test_voice.py test_background.py test_redirect.py test_access.py; do
  .venv/bin/python -I "$suite" || break
done
```

The tests use simulated desktop input and generated frames. A real Codex run also verified observation and an F5 keypress against a simulated screen. A real browser match and speech recognition during video playback were not tested.

## Remove OpenSky

End sharing and close the app. Check that the launchers below belong to this checkout. From the project folder, remove the shortcut only if no other integration uses it.

```bash
.venv/bin/python -I interrupt.py remove
rm -f "$HOME/.local/bin/OpenSky" "$HOME/.local/bin/opensky" "$HOME/.local/bin/freeSky"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/opensky.desktop"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/opensky.svg"
```

If you manually registered the optional MCP server, remove your registration with `codex mcp remove ubuntu_desktop`. The checkout and downloaded models remain in your project folder.
