# Ubuntu Desktop MCP for Codex

Control a GNOME Wayland desktop through 11 Model Context Protocol tools. After you approve a monitor in Ubuntu, Codex can inspect screenshots, wait for text to appear, click, drag, scroll, type and send keyboard shortcuts. PipeWire supplies frames and Tesseract reads English text locally.

**Stop sharing** with Ubuntu’s sharing indicator or the **Ctrl+Alt+X** shortcut registered below. Moving the mouse or pressing a key pauses input while screen observation continues.

## Install

Developed on Ubuntu 26.04 LTS with GNOME Wayland, Python 3.14 and the Codex CLI. Use a terminal in your local graphical session. Other desktops and X11 are untested.

The manual takeover guard requires read access to all detected physical input devices under `/dev/input`. Many accounts lack this permission. The guard polls for activity without reading event contents. Device access itself is sensitive because other programs with that permission could read keystrokes. The installer checks access and leaves permissions unchanged.

### 1. Install dependencies and run checks

```bash
sudo apt update
sudo apt install git python3-venv python3-gi python3-pil gir1.2-gtk-4.0 \
  gir1.2-gstreamer-1.0 gstreamer1.0-plugins-base gstreamer1.0-x \
  gstreamer1.0-pipewire xdg-desktop-portal-gnome libglib2.0-bin \
  dbus-daemon libnotify-bin tesseract-ocr tesseract-ocr-eng fonts-dejavu-core

git clone https://github.com/shohagranasuvo/ubuntu-desktop-mcp.git
cd ubuntu-desktop-mcp
./install.sh
```

Keep this checkout in place. The installer creates a virtual environment with access to Ubuntu’s Python packages, installs the pinned MCP dependencies and runs the automated checks. It does not request sharing or register anything.

### 2. Register the stop shortcut and server

Run these commands from the checkout after the checks pass. If you already have an `ubuntu_desktop` entry, inspect it with `codex mcp get ubuntu_desktop` before replacing it.

```bash
.venv/bin/python -I interrupt.py install
codex mcp add ubuntu_desktop -- "$PWD/.venv/bin/python" -I "$PWD/server.py"
codex mcp get ubuntu_desktop
```

Check for **Ctrl+Alt+X registered**. Resolve shortcut conflicts in GNOME Settings before starting. If the client times out during approval, set `tool_timeout_sec = 130` inside the existing `[mcp_servers.ubuntu_desktop]` section of `~/.codex/config.toml`.

## Start

Fully quit and reopen Codex after installing or updating this integration. Start a new chat. Open the app you want to control, hide private information, and give a specific instruction.

> Use ubuntu_desktop to type Hello Ubuntu in my blank editor. Verify the text, leave the file unsaved, and stop sharing.

> Use ubuntu_desktop to watch for “Export complete” for up to 30 seconds. Report the result and stop sharing.

Review Ubuntu's prompt, choose one monitor and allow keyboard and mouse control. The prompt may identify the program as Python. This is a custom GNOME Wayland MCP server. It starts with sharing off, runs under your account, opens no listening network port, and installs no privileged service.

## Take control

- Move the mouse, touch the touchpad or use the keyboard to pause automation. Physical input interrupts a running action. A character or click already sent can still land. The input guard checks for device activity without reading key codes, mouse coordinates or typed content.
- **Pausing leaves screen sharing and local analysis on.** Ask Codex to resume when ready. After resuming, Codex must inspect a fresh screenshot before acting.
- **Ctrl+Alt+X** ends sharing for all active instances of this integration. This GNOME custom shortcut can stop access even while a command is running. It cannot start or resume access. The global shortcut persists until removed. There is no double-Escape shortcut.
- You can also say “stop sharing”, use Ubuntu's sharing indicator or lock the desktop. Sessions expire after 5 idle minutes or 30 minutes total. Background scans do not reset these timers.

## What Codex sees

The shared monitor is sampled for changes about seven times per second. Tesseract reads English text locally after changes. The observer keeps the current state in memory. There is no saved video or text history. While working, Codex can request a fresh image, inspect detected text, wait for a phrase or a screen change, or ask for an updated image as part of an action. These tool results enter the chat and are subject to your account settings. Codex receives updates through tool calls. This setup does not continuously stream images or audio to a remote AI model.

Recognition may lag, miss text, or confuse controls. The whole monitor is shared. Input goes to the focused window, potentially on another monitor. Review approvals yourself, keep secrets out of view, and stop sharing immediately if focus changes unexpectedly. Use a trusted active session only.

## Tool reference

- `desktop_status` checks sharing, pause state and current screen and text revisions.
- `desktop_start` opens Ubuntu's system permission dialog. `desktop_observe` returns the latest screen, change rectangle, text scan, newly seen lines and scan age. Use `after_revision`, `wait_text` and `timeout_s` (up to 30) to wait. Set `include_image=false` for text only. Check `condition_met` and the OCR revision before relying on a match. A text-only result does not arm input.
- `desktop_screenshot` returns a single frame. Pointer, scroll, key and type tools accept `show_result=true` for a fresh frame with the result.
- `desktop_pause` blocks input. `desktop_resume` requires an explicit request from you. `desktop_stop` ends access.

## Local checks

Run these checks from the repository root without sharing your screen.

```bash
codex mcp get ubuntu_desktop
.venv/bin/python -I interrupt.py status
.venv/bin/python -I test_setup.py
.venv/bin/python -I test_live.py
.venv/bin/python -I test_stream.py
```

For a live test, run the following from that folder. Approve sharing for the test monitor. Leave the disposable test window visible. Wait for its prompts to move the mouse, then press Ctrl+Alt+X. The test uses the local server directly. No images or recognized screen contents go to chat during this check.

```bash
.venv/bin/python -I live_test.py
```

For a connection check without input, run `.venv/bin/python -I check_connection.py` instead.

## Remove

End sharing first. Run these commands from the repository root. Unregister the shortcut and the server, then restart Codex. The local integration folder can then be deleted.

```bash
.venv/bin/python -I interrupt.py remove
codex mcp remove ubuntu_desktop
```

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Manual takeover could not be armed | Confirm that your user has approved access to the physical devices. Consult your administrator if access is restricted. Avoid running the server as root. |
| GNOME rejected a pointer position | The server clears the previous view and blocks further input until a fresh screenshot. If this repeats, end sharing and check monitor scaling. Some scaled displays can reject positions near the edge. |
| Missing video components | Check the GStreamer packages above and run the checks inside the active GNOME session. |
| Missing or stale text | Check that `tesseract --list-langs` includes `eng`. Wait for the OCR revision to catch up and verify the image before acting. |

## Project files

- [server.py](server.py) exposes the tools over standard I/O and manages session lifetime.
- [portal.py](portal.py) handles approval, capture, coordinate conversion and input.
- [vision.py](vision.py) tracks screen changes and recognizes text.
- [interrupt.py](interrupt.py) manages the stop shortcut and manual takeover.
- [test_setup.py](test_setup.py), [test_live.py](test_live.py) and [test_stream.py](test_stream.py) check tool calls, simulated input, interruption and synthetic video. Only [live_test.py](live_test.py) sends real test input.
