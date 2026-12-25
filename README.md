# OpenSky

Type or speak a task in a native GTK 4 window on Ubuntu. Use **Drive** for direct control, **Guide** for advice, **Dry Run** to preview steps, or **Background** to work in one supported app. **Offline demo** lets you try the interface without sharing your screen.

**[Install OpenSky](SETUP.md) · [Set up extra modes](SETUP.md#extra-modes) · [Troubleshooting](SETUP.md#troubleshooting) · [MCP integration](docs/mcp.md)**

| Type immediately | Choose a private app |
| --- | --- |
| ![Home screen with text field and microphone](docs/images/home.png) | ![Background mode with model and app selectors](docs/images/background.png) |

## First task

1. Open **OpenSky** from Ubuntu's app menu. Leave **Drive** selected.
2. Type **Open Chess.com in Brave** and press Enter. Or choose **Connect desktop** to set up sharing before typing.
3. In Ubuntu's dialog, select one monitor and allow keyboard and mouse control. Hide private information first.
4. To speak, choose **Set up voice**, pick your microphone and **English commands**, then select **Desktop + microphone**. Try **open calculator**. Review custom requests and say **confirm**.
5. Watch the activity panel and check the result. Use the history icon to review or edit one of the last 12 tasks. History is held in memory for this window only.

**Ctrl+Alt+X ends a running task.** With OpenSky focused, you can also press Escape twice within 0.7 seconds. In Drive, moving the mouse or using the keyboard during automation pauses the task.

## Online voice and translation

Choose **Online voice** on the home screen. Select your microphone, then choose **Online · Speech to text** to keep the original language or **Online · Translate to English** for an English request. Click **Start online**, speak one short instruction, then pause for one second or click **Finish speaking**.

![Online voice with a microphone selector, speech mode and Start online button](docs/images/online.png)

For example, say “আমার কম্পিউটারে ক্যালকুলেটর খুলে দাও” in translation mode. Check that the preview asks to open Calculator. In Drive, say **confirm** or **cancel** in English within 20 seconds. You can also edit the request and press Enter. Spoken confirmation keeps local voice controls available during the task and for 15 seconds afterward. The **Run task** button uses text only.

**Privacy**. Starting online voice sends one clip of up to 18 seconds to OpenAI using your Codex sign-in. Account usage limits apply. OpenSky closes the microphone before sending and gives the transcription request no desktop tools. Only a separately confirmed task can run. Cancelling after upload discards the result but cannot recall the audio. For local speech recognition, choose **English commands** or an offline dictation language instead.

## Follow the blue icon

On Ubuntu GNOME, look for the blue OpenSky icon on the right of the top bar. It shows short updates like **Listening…**, **Checking screen**, **Typing** and **Paused**. When a spoken Drive task starts, OpenSky minimizes if the indicator is connected. Click the icon and choose **Show OpenSky** for details or **Stop task and sharing** to end access. The panel never displays dictated text or screen contents.

![Voice and screen input, local decisions, Codex planning, safety checks, and desktop control](docs/images/drive.svg)

Drive checks the shared screen and sends each requested desktop operation through the local input controls. It watches for screen changes and physical takeover. Partial speech can interrupt a task. Only a complete phrase can start one.

OpenSky asks Codex to leave sensitive final steps to you. Extra local checks pause Drive on some risky keystrokes and clicks on recognized buttons such as **Send** or **Buy**. Text recognition can miss buttons or misread labels. Review important actions yourself.

## Which mode should I choose?

| Mode | Example | What it can do |
| --- | --- | --- |
| Drive | Open Brave and find my Downloads folder | Uses Codex and Ubuntu's shared keyboard and pointer. Supports local English voice commands. |
| Guide | Where do I change the zoom level? | Explains the shared view. The Linux client refuses clicks and typing. |
| Dry Run | Show how you would change the zoom | Reports planned steps without posting input. Real screen sharing is still required. |
| Background | In the selected editor, focus the search field | Uses accessibility controls inside one running app. Requires a target name or PID. Unsupported actions are refused. |
| Offline demo | Click **Run offline demo** | Uses a local scripted planner and synthetic screen. No microphone, account or real input. |

The last four modes use the optional [Freefall Linux release v0.3.1](https://github.com/walidboulanouar/freefall/releases/tag/v0.3.1). OpenSky launches a new local planner for each task. Select ChatGPT to use your signed-in Codex CLI or choose another provider and enter its model name. Never enter credentials in the model field.

| Voice setup | Offline preview |
| --- | --- |
| ![Voice setup with microphone and language choice](docs/images/access.png) | ![Offline demo result with planned steps](docs/images/demo.png) |

| Watch progress | Take over |
| --- | --- |
| ![A running task with elapsed time and Stop and Pause buttons](docs/images/running.png) | ![A paused task with a Resume button](docs/images/paused.png) |

These screenshots use example tasks and simulated screen access. They show the interface, not a completed Chess.com match.

## Follow up or start fresh

Try **Open Chess.com in Brave**. When the result appears, choose **Follow up** and type **Open it in a second tab**. OpenSky can use the earlier request and result to understand “it”. Choose **New chat** to start with no earlier context.

Context is on by default for this window. OpenSky sends up to six recent AI requests and results from the last 30 minutes to the selected model. A replacement can include partial progress from the interrupted task. OpenSky skips stopped and failed tasks, local shortcuts and the offline demo. Changing modes, providers, models or target apps resets context. The model must check the current screen before acting. Always review important actions.

Open the history icon and turn off **Use recent context for follow-ups** to discard context for this window. **Clear recent tasks** also removes the visible list. Closing the app clears both. This does not erase anything already sent to a provider.

## Pause, stop or change your mind

- **Pause** or move the mouse during a Drive task to take over. OpenSky ends that run. **Resume** checks the current screen and sends the previous request and recent progress so Codex can check what already happened.
- **Stop** cancels the current run. It cannot undo actions already taken.
- **Change by text** in Drive. Pause, type in **Type a different task…** and press Enter or choose **Change task**. The old task stays stopped and the microphone stays off. In Guide, Dry Run and Background, use **Stop** before submitting another request.
- **Switch by voice** during a spoken Drive task. For example, say “Open Brave and play YouTube”. If a preview appears, say **confirm**. While it runs, say “FB” or “switch to Facebook”. The old worker stops. Review the proposed switch and say **confirm** within 20 seconds. The new request asks Codex to pause the relevant video and open Facebook. OpenSky reuses your existing grant if available. Cancel or silence leaves an interrupted task paused.
- During an English Drive task, say **actually, open my Downloads folder** to redirect it. After it finishes, you have 15 seconds to say **now find the newest PDF**. Wait for the preview and say **confirm**. Each change needs fresh confirmation. Choose **Finish listening** to end it early. Text tasks leave the microphone off.

## What can I say?

| Example | What happens |
| --- | --- |
| Open files, open calculator, open settings | Launches an installed application locally. |
| Open Brave and play YouTube, open Chess.com in Brave | Starts Drive when recognized clearly. A preview asks for confirmation if the recognizer is less certain. |
| Scroll down, switch window, new tab, next tab, zoom in | Acts on the current window or pointer location. |
| Search YouTube | Waits for a query and asks you to confirm before opening the search. |
| Open Downloads and find the newest PDF | Shows the recognized task for confirmation before sending it to Codex. |
| Ask Codex | Lets you dictate and edit a request before sending it. |
| Pause or stop | Pauses listening or ends the session. During local voice pause, screen sharing stays on until stopped. |

“Sky” is optional. Speak one instruction at a time. Within eight seconds of scrolling, “again” repeats the scroll and “a little more” repeats half the distance. Direct commands are English only. For local dictation, pick a language, speak one task and check the transcript before pressing Enter. This works in Drive, Guide, Dry Run and Background. Nearby people or audio from your speakers may trigger a command.

## Permissions and privacy

**Approve Drive once.** Choose one screen and allow keyboard and pointer control in Ubuntu. After a successful or paused task, OpenSky keeps the connection open while the sharing indicator is visible. The previous task's input channel, activity watcher and text recognition stop. Starting another task requires a new screen check. The connection ends after 5 idle minutes or 30 minutes total, or when you end sharing, change modes, lock the desktop or exit.

**End sharing** and **Ctrl+Alt+X** stop current access. For a different monitor or a clean start, use the settings icon → **Sharing permissions** → **Forget permissions**. This closes idle sharing and deletes saved OpenSky grants, including Freefall recipient choices. It does not change unrelated system permissions.

OpenSky asks Ubuntu to remember the screen selection across launches using the [RemoteDesktop portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html). If Ubuntu does not issue a token, the monitor changes or access is revoked, the picker may return. Freefall modes have separate screen and recipient approvals. A new provider or private app can prompt again. PID-based selections are never remembered.

Opening the window starts no capture. You decide whether to share. **Desktop only** never needs microphone access. In voice mode, the microphone starts after approval. Local speech recognition uses Silero VAD, Vosk and Whisper. OpenSky does not save recordings.

The entire chosen monitor is visible. Input goes to the focused window, which can be on another display. Keep credentials and private information out of view. Handle sign-in and permission prompts yourself.

For an approved Drive task, OpenSky passes your request, requested screenshots and recognized text to Codex. Account limits and data settings apply. The app uses a temporary local socket and grants only that task’s screen observation and input tools. The background agent cannot start or resume a new sharing session through that socket. Each task loses its connection when it ends. The desktop session can stay connected for the next task. The app leaves your global Codex configuration unchanged.

Guide, Dry Run and Background use a separate capture session. Review the service disclosure and select the correct window in Ubuntu. Wayland cannot automatically hide password managers. Upstream Linux tasks pass the request as a process argument and use temporary local activity logs, which OpenSky removes on normal exit. The upstream client defaults to rejecting actions requiring additional confirmation. Stop the task and do those steps yourself. Do not rely on manual takeover in Background mode. Use **Stop** or **Ctrl+Alt+X**.

## Scope and credits

OpenSky adds a GTK frontend, direct Ubuntu control and local voice workflows around the optional [Freefall Linux client and planner](https://github.com/walidboulanouar/freefall/tree/v0.3.1/clients) by the Freefall contributors ([MIT license](https://github.com/walidboulanouar/freefall/blob/v0.3.1/LICENSE)). The separate installer verifies the pinned release checksum. No Freefall binary or model weights are stored in this repository.

The Linux integration is experimental. The macOS companion overlay, spoken replies, full-duplex live conversation and system-wide push-to-talk are not included. The Linux modes require a compatible app and a working accessibility or portal backend.

OpenSky is an independent project. It requires an active Ubuntu desktop. Other distributions, X11 and unattended use are untested.
