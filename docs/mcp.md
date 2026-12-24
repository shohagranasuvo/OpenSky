# Using OpenSky as a standalone MCP server

This optional integration is separate from the GTK app. It uses its own sharing session and the approvals of your MCP client.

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
