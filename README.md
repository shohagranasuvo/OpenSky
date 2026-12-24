# OpenSky

**Control Ubuntu by voice.** Launch OpenSky, choose a microphone and select **Allow microphone & continue**. Approve one monitor in Ubuntu’s sharing dialog. Wait for **Mic on** and say **“Sky open calculator”**. Pause briefly after each command. Say **“Sky stop”** to finish.

OpenSky uses local English speech recognition and GNOME’s desktop portal. Local commands work without an AI account. For more complex tasks you can review a spoken request before sending it to the Codex CLI. The same app also provides 11 desktop tools over MCP.

## Voice commands

Start commands with “Sky” or “Open Sky”. The window shows the microphone level and preliminary command recognition. Voice mode checks the screen before desktop actions and skips background OCR. Actions wait for a complete phrase. English recognition depends on your microphone and accent. Keep other voices and media out of range.

| Say | Result |
| --- | --- |
| Sky open calculator | Launch Calculator. Also try Files, Settings, Text Editor, Brave, Firefox or Only Office. |
| Sky open YouTube | Visit YouTube in the default browser. Also try Canva, GitHub or browser (Google). |
| Sky switch window | Switch apps. “Sky show desktop” sends Super+D. |
| Sky scroll down / up | Scroll at the current pointer. “Sky page down” and “Sky page up” go to the focused app. |
| Sky next tab / previous tab | Send Ctrl+Tab or Ctrl+Shift+Tab. |
| Sky zoom in / zoom out / reset zoom | Send the corresponding Ctrl shortcut to the focused app. |
| Sky show commands | Request the OpenSky window. |
| Sky search / Sky search YouTube | Wait for the prompt, speak a query, then review the preview. Say “Sky confirm” to search Google or YouTube, or “Sky cancel”. Each step expires after 20 seconds. |
| Sky ask Codex | Wait for the prompt and dictate one task. Sharing and the mic turn off. Check the editable transcript, then click **Send to Codex** or **Discard**. |
| Sky pause | Release the mic and pause input. Screen sharing stays on. Click **Resume microphone** to continue. |
| Sky stop | End both permissions. “Stop listening”, “stop sharing” and “stop” also work. |

**Ctrl+Alt+X** is the emergency stop. You can also close OpenSky, use **Stop sharing** or end the session via Ubuntu’s sharing indicator. Moving a physical mouse or using the keyboard pauses the controller and releases the microphone. Use the window to resume. Sessions expire after five idle minutes or 30 minutes total.

### Permission and privacy

- Nothing listens before you launch the app and approve a session. There is no always-on wake service. The app requests microphone consent in its own window, then asks Ubuntu for screen and input control. It opens the selected microphone only after portal approval and the manual takeover check.
- [Silero VAD](https://github.com/snakers4/silero-vad) detects speech and filters background noise. Vosk streams command recognition using [vosk-model-small-en-us-0.15](https://alphacephei.com/vosk/models). [Whisper base.en](https://huggingface.co/ggerganov/whisper.cpp) checks unclear commands and transcribes dictation offline. Let the voice meter settle between phrases. Dictation is limited to 18 seconds. OpenSky does not save audio, screenshots or a transcript history. It displays recognition feedback as text. Closing, locking or revoking access ends the session.
- Anyone or any audio within microphone range can trigger a command. The wake phrase does not authenticate a speaker. Local actions are restricted to the table above. Check which window has focus before speaking. Never dictate credentials.
- Opening a website contacts that site. Searches send the confirmed query through your browser. A reviewed AI task goes to Codex as a CLI argument and may appear in process listings and Codex history. Codex uses your existing permissions, account limits and billing. Its desktop tools request a separate approval. Audio is never sent to Codex.

## Install

Developed on Ubuntu 26.04 LTS with GNOME Wayland, Python 3.14 and the Codex CLI. Use a terminal in your local graphical session. Other desktops and X11 are untested.

The manual takeover guard requires read access to all detected physical input devices under `/dev/input`. Many accounts lack this permission. The guard polls for activity without reading event contents. Device access itself is sensitive because other programs with that permission could read keystrokes. The installer checks access and leaves permissions unchanged.

### Install dependencies and run checks

For optional AI tasks, install the [Codex CLI](https://developers.openai.com/codex/cli/) and sign in. Run the commands below from a graphical Ubuntu session.

```bash
sudo apt update
sudo apt install git pulseaudio-utils xdg-terminal-exec python3-venv python3-gi python3-pil gir1.2-gtk-4.0 \
  gir1.2-gstreamer-1.0 gstreamer1.0-plugins-base gstreamer1.0-x \
  gstreamer1.0-pipewire xdg-desktop-portal-gnome libglib2.0-bin \
  dbus-daemon libnotify-bin tesseract-ocr tesseract-ocr-eng fonts-dejavu-core

git clone https://github.com/shohagranasuvo/OpenSky.git
cd OpenSky
./install.sh
```

Keep this checkout in place. The installer creates a virtual environment, downloads and verifies three models (about 183 MiB to download, 211 MiB installed), runs checks, registers the stop shortcut, installs `OpenSky`, `opensky` and the legacy `freeSky` alias in `~/.local/bin` and adds an OpenSky launcher. It leaves the existing Codex configuration unchanged. Sharing stays off during installation.

## Start

Press Super, search for **OpenSky** and select the app. Choose your input in the voice window. Use Refresh after connecting a new microphone. You can also type `OpenSky` or `opensky` in Terminal. Starting the app alone leaves screen sharing off.

To upgrade an existing checkout, run `git pull --ff-only` and then `./install.sh` in the original directory.

```bash
OpenSky --check
OpenSky
OpenSky --voice
OpenSky --text
OpenSky "Open Calculator, multiply 37 by 19 and verify the result."
```

If the command is missing from your shell path, run `~/.local/bin/OpenSky`. Use `--text` for the original typed prompt. Keep Terminal open during a Codex task. Open the target application and hide private content before approving access.

### Optional integration with an existing Codex client

The launcher works without permanent registration. To expose OpenSky in all Codex chats, first check whether `codex mcp get ubuntu_desktop` already shows a server you want to keep. If that name is available, run the following and restart Codex.

```bash
codex mcp add ubuntu_desktop -- "$HOME/.local/bin/OpenSky" --mcp
```

The server identifies itself as OpenSky. The connection name `ubuntu_desktop` preserves existing prompts.

> Use ubuntu_desktop to type Hello Ubuntu in my blank editor. Verify the text, leave the file unsaved, and stop sharing.

> Use ubuntu_desktop to watch for “Export complete” for up to 30 seconds. Report the result and stop sharing.

Review Ubuntu's prompt, choose one monitor and allow keyboard and mouse control. The prompt may identify the program as Python. This is a custom GNOME Wayland MCP server. It starts with sharing off, runs under your account, opens no listening network port, and installs no privileged service.

## Take control during a Codex task

- Move the mouse, touch the touchpad or use the keyboard to pause automation. Physical input interrupts a running action. A character or click already sent can still land. The input guard checks for device activity without reading key codes, mouse coordinates or typed content.
- **Pausing leaves screen sharing and local analysis on.** Ask Codex to resume when ready. After resuming, Codex must inspect a fresh screenshot before acting.
- **Ctrl+Alt+X** ends sharing for all active instances of this integration. This GNOME custom shortcut can stop access even while a command is running. It cannot start or resume access. The global shortcut persists until removed. There is no double-Escape shortcut.
- You can also ask Codex to stop sharing, use Ubuntu's sharing indicator or lock the desktop. Sessions expire after 5 idle minutes or 30 minutes total. Background scans do not reset these timers.

## What Codex sees

In MCP sessions the shared monitor is sampled for changes about seven times per second. Tesseract reads English text locally after changes. The observer keeps the current state in memory. There is no saved video or text history. While working, Codex can request a fresh image, inspect detected text, wait for a phrase or a screen change, or ask for an updated image as part of an action. These tool results enter the chat and are subject to your account settings. Codex receives updates through tool calls. This setup does not continuously stream images or audio to a remote AI model.

Recognition may lag, miss text, or confuse controls. The whole monitor is shared. Input goes to the focused window, potentially on another monitor. Review approvals yourself, keep secrets out of view, and stop sharing immediately if focus changes unexpectedly. Use a trusted active session only.

## Tool reference

- `desktop_status` checks sharing, pause state and current screen and text revisions.
- `desktop_start` opens Ubuntu's system permission dialog. `desktop_observe` returns the latest screen, change rectangle, text scan, newly seen lines and scan age. Use `after_revision`, `wait_text` and `timeout_s` (up to 30) to wait. Set `include_image=false` for text only. Check `condition_met` and the OCR revision before relying on a match. A text-only result does not arm input.
- `desktop_screenshot` returns a single frame. Pointer, scroll, key and type tools accept `show_result=true` for a fresh frame with the result.
- `desktop_pause` blocks input. `desktop_resume` requires an explicit request from you. `desktop_stop` ends access.

## Local checks

Run these checks from the repository root without sharing your screen.

```bash
./OpenSky --check
.venv/bin/python -I interrupt.py status
.venv/bin/python -I test_setup.py
.venv/bin/python -I test_live.py
.venv/bin/python -I test_stream.py
.venv/bin/python -I test_voice.py
```

For a live voice check, launch OpenSky, grant access and wait for the input meter. Say “Sky open calculator”, let Calculator appear, then say “Sky stop”. Confirm the microphone and screen sharing indicators disappear. Test physical takeover separately by moving your mouse and returning to the window. The microphone should stay off until you click Resume.

For a live keyboard and pointer test, run the following from that folder. Approve sharing for the test monitor. Leave the disposable test window visible. Wait for its prompts to move the mouse, then press Ctrl+Alt+X. The test uses the local server directly. No images or recognized screen contents go to chat during this check.

```bash
.venv/bin/python -I live_test.py
```

For a connection check without input, run `.venv/bin/python -I check_connection.py` instead.

## Remove

End sharing first. Remove the launcher and command for this checkout.

```bash
rm "$HOME/.local/bin/OpenSky" "$HOME/.local/bin/opensky" "$HOME/.local/bin/freeSky" "${XDG_DATA_HOME:-$HOME/.local/share}/applications/opensky.desktop"
```

If you registered this server permanently, remove that entry with `codex mcp remove ubuntu_desktop`. If no other Ubuntu Desktop MCP installation uses the shortcut, run `.venv/bin/python -I interrupt.py remove` from the checkout. Restart Codex before deleting the checkout.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| No voice input | Choose the correct microphone in Settings → Sound. Check mute, then use Refresh and start again. The laptop mic may work better than a Bluetooth headset. OpenSky checks the recording route before recognition and periodically while listening. If the actual source differs from your selection, it ends the session. |
| Missing speech model | Run `.venv/bin/python -I setup_voice.py` from the checkout. Installation needs internet access to retrieve the models. |
| Commands not recognized | Wait for Mic on. Say the full command without pausing after “Sky”. Pause between instructions and try a quiet room. |
| AI task did not open | Check that Codex is on PATH and signed in. Install xdg-terminal-exec or gnome-terminal. |
| Manual takeover could not be armed | Confirm that your user has approved access to the physical devices. Consult your administrator if access is restricted. Avoid running the server as root. |
| GNOME rejected a pointer position | The server clears the previous view and blocks further input until a fresh screenshot. If this repeats, end sharing and check monitor scaling. Some scaled displays can reject positions near the edge. |
| Missing video components | Check the GStreamer packages above and run the checks inside the active GNOME session. |
| Missing or stale text | Check that `tesseract --list-langs` includes `eng`. Wait for the OCR revision to catch up and verify the image before acting. |

## Project files

- [voice_window.py](voice_window.py) displays permissions, the input meter and AI request review.
- [voice.py](voice.py) handles local recognition, command routing and microphone lifecycle.
- [setup_voice.py](setup_voice.py) retrieves all three models and checks their SHA-256 digests.
- [test_voice.py](test_voice.py) exercises the decoder, commands and session boundaries without microphone access.

- [server.py](server.py) exposes the tools over standard I/O and manages session lifetime.
- [portal.py](portal.py) handles approval, capture, coordinate conversion and input.
- [vision.py](vision.py) tracks screen changes and recognizes text.
- [interrupt.py](interrupt.py) manages the stop shortcut and manual takeover.
- [test_setup.py](test_setup.py), [test_live.py](test_live.py) and [test_stream.py](test_stream.py) check tool calls, simulated input, interruption and synthetic video. Only [live_test.py](live_test.py) sends real test input.
