# OpenSky

Control your Ubuntu desktop with text or English voice commands. OpenSky is a native GTK 4 app for GNOME on Wayland. It can open apps locally and send more complex requests to Codex in the background.

**[Install OpenSky](SETUP.md) · [Fix a connection problem](SETUP.md#troubleshooting) · [Optional MCP integration](docs/mcp.md)**

| Choose access | Type a request |
| --- | --- |
| ![Startup window with desktop only and microphone options](docs/images/access.png) | ![Text input containing Open Chess.com in Brave](docs/images/text.png) |

## First task

1. Open **OpenSky** from Ubuntu’s app menu.
2. Choose **Desktop only** to type. For voice, choose a microphone and click **Desktop + microphone**. **Not now** lets you draft a task without starting a session.
3. In Ubuntu’s sharing dialog, select one monitor and allow keyboard and mouse control. Hide private windows first.
4. Type **Open Chess.com in Brave** and press Enter. For a custom spoken request, check what OpenSky heard and say **confirm**. For a simple local voice test, say **open calculator**.
5. Watch the activity panel. When a task finishes, the result appears in the same window. Check the result on your desktop.

**Ctrl+Alt+X ends sharing.** You can also use Ubuntu’s sharing indicator.

| Watch progress | Take over |
| --- | --- |
| ![A running task with elapsed time and Stop and Pause buttons](docs/images/running.png) | ![A paused task with a Resume button](docs/images/paused.png) |

These screenshots use example tasks and simulated screen access. They show the interface, not a completed Chess.com match.

## Pause, stop or change your mind

- **Pause** or move the mouse during a background task to take over. OpenSky ends that run. **Resume** asks for fresh access and sends the previous request and recent progress so Codex can check what already happened.
- **Stop** cancels the current run. It cannot undo actions already taken.
- **Switch by voice** during a confirmed spoken task. For example, say “Open Brave and play YouTube”, confirm, then say “FB” or “switch to Facebook”. The old worker stops. Review the proposed switch and say **confirm** within 20 seconds. The new request asks Codex to pause the relevant video and open Facebook. Ubuntu may ask for access again. Cancel or silence leaves an interrupted task paused.
- After a YouTube voice task finishes, a 15-second countdown gives you time to change your mind. Choose **Finish listening** to end it early. Text tasks leave the microphone off.

## What can I say?

| Example | What happens |
| --- | --- |
| Open files, open calculator, open settings | Launches an installed application locally. |
| Scroll down, switch window, next tab, zoom in | Acts on the current window or pointer location. |
| Search YouTube | Waits for a query and asks you to confirm before opening the search. |
| Open Downloads and find the newest PDF | Shows the recognized task for confirmation before sending it to Codex. |
| Ask Codex | Lets you dictate and edit a request before sending it. |
| Pause or stop | Pauses listening or ends the session. During local voice pause, screen sharing stays on until stopped. |

“Sky” is optional. Speak one instruction at a time. Speech recognition is English only. Nearby people or audio from your speakers may trigger a command.

## Permissions and privacy

OpenSky asks at startup. You decide whether to share. **Desktop only** never needs microphone access. In voice mode, the microphone starts after approval. Local speech recognition uses Silero VAD, Vosk and Whisper. OpenSky does not save recordings.

The entire chosen monitor is visible. Input goes to the focused window, which can be on another display. Keep credentials and private information out of view. Handle sign-in and permission prompts yourself.

For an approved background task, OpenSky passes your request, requested screenshots and recognized text to Codex. Account limits and data settings apply. The app uses a temporary local socket and grants only that task’s screen observation and input tools. The background agent cannot start or resume a new sharing session through that socket. The grant ends with the run, on revocation, after 5 idle minutes or after 30 minutes total. New tasks can require new approval. The app leaves your global Codex configuration unchanged.

OpenSky is an independent project. It requires an active Ubuntu desktop. Other distributions, X11 and unattended use are untested.
