<p align="center"><img src="icons/org.opensky.Voice.svg" width="112" alt=""></p>
<h1 align="center">OpenSky</h1>
<p align="center">A desktop assistant for Ubuntu. Say or type a task and watch it being done.</p>

[![A spoken request turns into steps that OpenSky carries out on an Ubuntu desktop.](media/brag.gif)](media/brag.mp4)

[Watch the video with sound](media/brag.mp4)

## Install

1. Download **OpenSky-1.1.0-installer.sh** from [Releases](https://github.com/shohagranasuvo/OpenSky/releases/latest).
2. Open a terminal in your Downloads folder and run:

```bash
bash OpenSky-1.1.0-installer.sh
```

3. Press **Super**, type **OpenSky** and press **Enter**.

For Ubuntu 26.04 with GNOME. The installer asks before it needs your password, and downloads about 265 MB. A newer installer updates OpenSky in place. [More about installing](SETUP.md)

## Use it from Claude, Codex, VS Code and other AI apps

Open **Settings > AI apps** and press **Connect** beside the app, or run `OpenSky --connect` in a terminal. Restart that app, then ask it: *Use opensky to open the text editor and type Meeting at 10.* [More about MCP](docs/mcp.md)

## What it is

Type or speak a task in a native GTK 4 window on Ubuntu. Use **Drive** for direct control, **Guide** for advice, **Dry Run** to preview steps, or **Background** to work in one supported app. **Offline demo** lets you try the interface without sharing your screen.

**[Install OpenSky](SETUP.md) · [Set up extra modes](SETUP.md#extra-modes) · [Troubleshooting](SETUP.md#troubleshooting) · [MCP integration](docs/mcp.md)**

![OpenSky demo: a spoken request opens Brave, creates kitten images in Canva, then opens GitHub, while the assistant shows each step](docs/images/opensky-demo.gif)

*Real run, shortened: waiting time is sped up (the badge shows the speed) and the GitHub page is blurred for privacy. Recorded before the redesign: the bar at the top is now the [floating assistant](#floating-assistant) below.*

| Type immediately | Choose a private app |
| --- | --- |
| ![Home screen with text field and microphone](docs/images/home.png) | ![Background mode with model and app selectors](docs/images/background.png) |

## Choose your voice and planner models

The **Voice** list shows every speech model OpenSky can use. On-device Whisper models (Base English, Base, Small, Medium, Large v3 Turbo) run on your CPU, and audio never leaves the computer. Models that are not downloaded yet show their size: select one to download it inside the app. Each download is pinned to one upstream revision and checked by SHA-256. Online audio models from your ChatGPT plan appear in the same list when your account offers them. **Automatic** uses an online audio model if your account has one; otherwise it uses Whisper Base English when the speech language is English, and Whisper Small for Bangla or Auto.

Pick the spoken language next to the model. **English** or **বাংলা** skips Whisper's language detection and makes recognition about twice as fast. The **Planner** list shows the models on your ChatGPT plan for Drive.

With an on-device model, recognized commands such as “open calculator”, “scroll down”, “cancel” and clear English instructions run immediately, with no cloud call. Bangla and unclear phrases are sent to OpenAI **as text only** for cleaning up and translation. Background chatter is dropped.

## Fast Drive (Freefall brain)

Drive now runs on the [Freefall](https://github.com/walidboulanouar/freefall) brain by default: OpenSky starts one private planner on your computer, streams changed frames from the screen you shared, and runs its steps through the same Ubuntu input permission. On OpenSky's nested-desktop benchmark it finished the same 7 tasks in 77.7 s instead of 131.5 s. Your request is the permission: it does not stop to ask before a step.

Change it under **Settings > AI connection > Advanced** (Fast or Classic). Accounts, keys and models are under [AI connection](#ai-connection). The full roadmap is in [PLAN.md](PLAN.md).

On the Fast engine:

- A blue-violet pointer flies to where the next click or keystroke lands, then fades.
- **Guide** draws on top of your screen instead of acting: boxes, arrows, numbered steps, a pointer with a label and an answer card. It never clicks or types. The drawings fade after a few seconds and never take a click.
- Hold **Super+Alt+Space** in any app, speak, and let go to send.
- Click the floating circle for the panel: an ask field, a **Drive / Guide** switch, the current task and recent steps.

The first time OpenSky opens after this update, a short setup asks which planner to use, explains screen sharing, tests the microphone and starts the planner once. The gear in the window's title bar opens the settings, which hold AI connection, Voice (spoken replies, off by default and made on this computer), Shortcuts, App notes, History, Privacy and Planner status with a restart button.

- **Private mode** (Settings > Privacy) keeps OpenSky to the app in front when a task starts. Everything else on screen, including windows on top of it, is blacked out before a frame leaves your computer. Clicks and keys stay in that app.
- **App notes** are short instructions for one app, such as "write in British English". They are used only while that app is in front.
- **History** lists recent tasks with each step's timings, plus **Run again** and saved **routines**.

## What runs without AI

Known sites, searches, installed apps by their exact name ("Open VLC"), "Minimize all apps", scrolling, tabs and zoom run at once, with no AI request. If you pause in the middle of a sentence in hands-free mode ("Open … YouTube"), OpenSky waits up to 3 seconds for the rest.

## AI connection

![Settings page with the account in use, its plan limits and the ways to change it](docs/images/connection.png)

The dot beside the model's name, at the bottom left of the window, shows whether the next task can be planned: green yes, amber a limit is reached, red no. Click it for **Settings > AI connection**.

- **ChatGPT account** shows who is signed in, the plan and how much of each limit is used. **Change account** signs in with another one in a private browser window, a normal one, or with a code on any device. You stay signed in with the current account until the new one is complete. This is the sign-in of the Codex CLI, so Codex in your terminal changes with it.
- **Thinking** sets how long the model in use thinks before each step: Low, Medium, High, Extra high and, where the model has it, Maximum. Low is the start: it is the fastest and enough for most tasks. The list shows only what the model offers. The engine cannot set a level for models used with an API key, or for Ollama, and says so there.
- **Antigravity** uses the [Antigravity CLI](https://antigravity.google/docs/cli/overview) on your computer and your Google account. Antigravity runs the whole task itself with OpenSky's desktop tools, which is how Google allows other programs to use it. In that task it cannot run commands, change files, use the web or use your other MCP servers, whatever you allow it elsewhere, and OpenSky deletes the task's record afterwards. It is slower than ChatGPT: expect 15 seconds or more for a step, and minutes when Google has no free capacity. Guide mode is not available with it.
- **Claude**: Anthropic [does not let other apps](https://code.claude.com/docs/en/legal-and-compliance) sign in with a Claude Pro or Max plan. Use an Anthropic API key, or give OpenSky tasks from your own Claude Code (**Settings > AI apps**).
- **API keys** for Anthropic, OpenAI, Google Gemini, OpenRouter and DeepSeek. **Save and check** asks the service first: a rejected key is never saved over a working one. **Key accepted** means the service knows the key. **Test** sends one very small request to the chosen model, which also proves that the account has credit. A Claude Pro or Max plan is not an API key.
- **Your own server** is any address with an OpenAI-compatible interface: a model on an online GPU, or NVIDIA NIM, Groq, Hugging Face or Mistral. Paste the `https://` address and its key, press **Save and check**, choose a model, then **Test**. The test shows the model one small picture, because a model that cannot see images cannot use a screen. The key is sent to that address only, and is forgotten when you change to another host. Everything the planner sees goes to this server, so protect it with a key and check that the GPU service allows a server. An online GPU stops after some hours; the dot turns red when it does.
- **Models on this computer** finds a running Ollama or LM Studio. Nothing leaves the computer.

Keys stay in your login keyring. Each goes only to its own service and to the planner on this computer.

## Speed and precise control

Drive sends the current screen with your request, so the planner can act on its first turn instead of first asking to look. It can batch safe steps, such as clicking a field, typing and pressing Enter, into one action with a single result image. OpenSky also lists the active window's accessible controls (buttons, menus, tabs, fields) and activates them exactly by name, an approach adapted from Freefall's element tables. In OpenSky's nested-desktop benchmark this halved task time (88 s to 43 s for four tasks) and fixed misplaced clicks. Accessible control names from the active window are sent to Codex along with the screenshot. Password fields are never listed.

## Listen when OpenSky opens

In Drive, turn on **Listen on open** to start hands-free translation each time you launch the app. This setting applies to your Linux user. When you open OpenSky it selects an available unmuted input, preferring your default. Wait for **Listening** in the top bar. Speak in Bangla or English, then pause briefly to send. With an online voice model, detected speech, including other voices, goes to OpenAI. With an on-device model, only the recognized text of phrases that need translation goes to OpenAI. Recognized commands run automatically. To turn off automatic listening, say **stop listening** or press **Ctrl+Alt+X**, then uncheck **Listen on open**. Stopping the mic lasts until you restart voice or reopen the app. OpenSky does not launch at login.

The top bar shows when speech is detected, when it is being translated, and what the desktop assistant is doing. During longer tasks you can see the current activity, step number and elapsed time. Open the menu to cancel a voice task while keeping the mic on. Say **actually, open calculator** to change course. Spoken interruptions need an online response. Press Ctrl+Alt+X for an immediate stop. Only complete translated commands can start work in this mode. A new request can use recent results and partial progress in this window. Say **clear memory** to forget them.

## Models and speech activity

Check the two lines under the OpenSky header or open the GNOME top-bar menu to see voice and planner activity separately. Say **Which AI model are you using?** for a local answer after transcription. The idle voice label uses the local Codex model cache. During speech processing it updates from the speech session. Drive uses your configured Codex model when the local cache lists it as image-capable. **Auto** means the exact model is unavailable locally. Local shortcuts use no planning model.

**Listening** uses volume and pauses to split microphone audio into clips. The selected voice model recognizes each clip, including interruptions and follow-ups. With an online voice model, background sounds and nearby voices can be uploaded. The sent count tracks accepted audio turns in the current hands-free session. Silence does not initiate transcription or model discovery. A previous connection can stay open for reuse, and an active desktop task can keep using its planner to finish work.

While Drive is working, the same speech check runs independently. The main window shows the latest accepted utterance and its translation. A new instruction waits for the current task. Say **actually…** to replace it or **cancel** to interrupt. Microphone detection cannot identify the speaker. Nearby voices and recordings can trigger it.

## Drive navigation and planning

With desktop access, say or type **move the pointer to the center**, **move the mouse to the bottom right**, **next tab**, **previous tab**, **new tab**, **switch windows**, **show desktop**, **zoom in**, **zoom out** or **reset zoom**. These whole requests run locally after recognition. Pointer movement alone never clicks. Keep the intended app in front. If OpenSky has focus, input is blocked until control returns to your app.

For a specific target or multi-step task, try **Click the Name field, type Ocean 42, and check the text without submitting**. Drive asks the planner for a short plan on its first screen check. The OpenSky task window shows the plan and recent actions. The top bar uses generic labels to protect private details. The planner checks screenshots after input. A missing final image or a failed last input is flagged for review.

On scaled GNOME displays OpenSky combines absolute positioning with relative motion to reach the edges. Typing uses direct keys for ASCII and Ctrl+Shift+U composition for Bangla and other Unicode text. Composition depends on the application. Check the result before submitting. Manual mouse and keyboard activity still pauses automation.

## First task

1. Open **OpenSky** from Ubuntu's app menu. Leave **Drive** selected.
2. Select **Set up voice → English commands**, choose your microphone, then click **Quick voice**.
3. Wait for **Listening…** and say “Open YouTube in Brave.” OpenSky sends the YouTube home page to Brave. It does not pick a video. You can also type the command in Drive and press Enter.
4. Say “Actually, open Facebook” within 15 seconds to use the same browser. Say **stop** to turn off listening. Quick voice uses local recognition and never requests screen access.
5. For desktop shortcuts and custom requests, choose **Desktop + microphone** instead. If Ubuntu prompts, select a monitor and allow keyboard and mouse control. Review custom requests and say **confirm**.

**Ctrl+Alt+X ends a running task.** With OpenSky focused, you can also press Escape twice within 0.7 seconds. In Drive, moving the mouse or using the keyboard during automation pauses the task.

## Hands-free voice and translation

With the OpenSky home window focused in Drive, press **F8** and then **Enter**. You can also choose **Hands-free → Start hands-free**. Check your microphone before starting. English translation is selected by default for Bengali and other languages. Choose **Speech to text** to keep the original language.

Wait for **Listening…** once. Speak in short phrases with a brief pause between commands. Try “Open YouTube in Brave”, “Scroll down”, then “Open Facebook”. OpenSky keeps the selected browser in context. It listens during transcription and while a task runs. Commands execute in order without a separate **confirm**. Ubuntu may ask for desktop access. Stay on the intended page for scrolling.

- Say **cancel** to interrupt the current task and clear waiting commands. Say **actually, open calculator** to replace a task.
- Say **clear memory** to discard recent context. **Again** repeats the previous supported launch or page command.
- Say **stop listening** or press **Ctrl+Alt+X** to stop voice control and end sharing. Voice recognition can take time. The shortcut works during transcription.

**Privacy**. Hands-free has no idle or total listening timeout. With an online voice model, detected speech, including nearby voices and media, can go to OpenAI using your Codex sign-in and trigger tasks. With an on-device model, audio stays on the computer and only text that needs translation is sent. Account limits apply. Audio is held in memory. Clips over 18 seconds are skipped. The queue holds up to five waiting clips and eight waiting instructions. Requests over 90 seconds old are skipped. Cancelling cannot recall an upload. Desktop permissions expire separately. Locking the screen, changing or losing the microphone, an explicit pause or a sensitive action requiring review stops hands-free mode. Taking over with the keyboard or mouse interrupts the current desktop action and drops waiting tasks. Say a new instruction when ready.

Choose **One request** for a single task. Spoken confirmation and subsequent voice controls also send audio to OpenAI. Custom tasks in this mode still ask for confirmation. **Quick voice** uses local recognition for app and site launches. Other modes use one editable transcript.

## Follow the blue icon

On Ubuntu GNOME, look for the blue OpenSky icon on the right of the top bar. It is there while OpenSky runs, also with the window closed. During a task it shows short updates like **Listening…**, **Checking screen**, **Typing** and **Paused**. When a spoken Drive task starts, OpenSky minimizes if the icon is connected. Its menu has **Open OpenSky**, **Settings**, **Cancel current voice task**, **Stop task, mic and sharing** and **Quit OpenSky**. It never displays dictated text or screen contents.

Closing the window keeps OpenSky running. **Quit OpenSky** (in the window, this menu or the floating assistant's panel) ends everything: both icons, the microphone, screen sharing and the planner.

![Voice and screen input, local decisions, Codex planning, safety checks, and desktop control](docs/images/drive.svg)

Drive checks the shared screen and sends each requested desktop operation through the local input controls. It watches for screen changes and physical takeover. Online interruptions take effect after transcription. Only a complete phrase can start one.

Your request is the permission. Drive never stops to ask for approval, **including for sending, deleting, buying and passwords**, so say what it must not do and press **Ctrl+Alt+X** to stop it. Start with a direct command such as **Send Maya a message saying I am outside**. Use **Draft** to leave it unsent. Hands-free mode cannot verify who is speaking, so nearby voices may trigger sends.

## Which mode should I choose?

| Mode | Example | What it can do |
| --- | --- | --- |
| Drive | Open Brave and find my Downloads folder | Uses Codex and Ubuntu's shared keyboard and pointer. Supports local English voice commands. |
| Guide | Where do I change the zoom level? | Explains the shared view. The Linux client refuses clicks and typing. |
| Dry Run | Show how you would change the zoom | Reports planned steps without posting input. Real screen sharing is still required. |
| Background | In the selected editor, focus the search field | Uses accessibility controls inside one running app. Requires a target name or PID. Unsupported actions are refused. |
| Offline demo | Click **Run offline demo** | Uses a local scripted planner and synthetic screen. No microphone, account or real input. |

The last four modes use the optional [Freefall Linux release v0.3.1](https://github.com/walidboulanouar/freefall/releases/tag/v0.3.1). OpenSky launches a new local planner for each task. Select ChatGPT to use your signed-in Codex CLI or choose another provider and enter its model name. Never enter credentials in the model field.

| A running task | Settings |
| --- | --- |
| ![A running task with timed steps and a Stop button](docs/images/running.png) | ![Voice settings with the speech model, language and spoken replies](docs/images/access.png) |

These screenshots use example tasks.

## Follow up or start fresh

Try **Find the newest PDF in Downloads**. When the result appears, choose **Follow up** and type **Open it**. OpenSky can use the earlier request and result to understand “it”. Choose **New chat** to start with no earlier context.

Context is on by default for this window. During hands-free use, OpenSky can include the 12 most recent successful requests and results, including app launches and scrolling, with the next Drive task. The three most recent entries can include the proposed plan and recent activity, kept separate from the outcome. Session context stays in memory through idle periods. Outside hands-free mode the limit is six items from the last 30 minutes. A replacement can include partial progress from the interrupted task. OpenSky skips stopped and failed tasks, offline shortcuts and the offline demo. Changing modes, providers, models or target apps resets context. The model must check the current screen before acting. Always review important actions.

Open the history icon and turn off **Use recent context for follow-ups** to discard context for this window. **Clear recent tasks** also removes the visible list. Closing the app clears both. This does not erase anything already sent to a provider.

## Floating assistant

![The floating glass circle listening, with your words in a small capsule](docs/images/overlay-capsule.png)

A 56-pixel glass circle stays on screen while OpenSky runs, also when its window is minimized or closed. Drag it anywhere: it remembers the place. It never takes the keyboard, and clicks beside it reach the app below. **Quit OpenSky** removes it at once.

| The circle shows | Meaning |
|---|---|
| OpenSky's mark | Ready |
| Bars around it | Listening. They follow your real microphone level |
| A turning gradient ring | Thinking |
| A ring that fills | Working |
| A pulsing orb | Reading an answer aloud. It follows the voice |
| Green check, for a moment | Done |
| Red exclamation mark | A problem |
| Gray microphone | Muted |

- It opens into a small capsule while you speak, at the start of a task and for the answer, then closes by itself. Point at it to see the current step. Typed text, passwords, tokens and long numbers are never shown.
- **Click it** for the panel: a field for a new instruction (it replaces the running task), microphone, Drive or Guide, the task and its latest step, the answer, pause, resume, stop, **Open OpenSky** and **Quit OpenSky**.
- OpenSky does not ask before a step. The panel asks only about things outside a task, such as who may receive your screen in Guide, Dry Run and Background.
- It follows the desktop's light or dark style and its **Reduce animation** setting.

![The panel next to the circle during a task](docs/images/overlay-with-app.png)

| Shortcut | Action |
|---|---|
| Super+Alt+O | Show or hide the circle |
| Super+Alt+V | Start voice input |
| Super+Alt+M | Turn the microphone on or off |
| Super+Alt+E | Open or close the panel |
| Super+Alt+X | Stop the running task (Ctrl+Alt+X still works) |

On Ubuntu and other GNOME desktops the assistant is a GNOME Shell extension, which is what allows real blur behind the glass. `install.sh` installs and enables it. On Wayland, log out and back in once after installing or updating it. Change its shortcuts in **Settings > Shortcuts**.

On other desktops OpenSky opens the same circle as a window, with tinted glass instead of blur. It needs one more package, see [SETUP.md](SETUP.md#1-install-the-system-packages). On X11 desktops such as XFCE it is an always-on-top window. On KDE Plasma, Hyprland, Sway and other wlroots desktops it is a layer-shell surface (this one is untested on a real desktop). Other Wayland desktops place it themselves. These desktops do not let apps register global shortcuts, so add them in your desktop's keyboard settings with the command `~/.local/share/OpenSky/overlay_window.py` followed by `stop`, `voice`, `mic`, `panel`, `show` or `hide`. Shortcuts cannot approve anything. Ctrl+Alt+X keeps working everywhere it was set up.

Set `OPENSKY_OVERLAY=off` to turn the assistant off, or `OPENSKY_OVERLAY=window` to use the window instead of the extension. To remove the extension, run `overlay/install-extension.sh remove`.

## Pause, stop or change your mind

- **Move the pointer, click, scroll or press a key** during a Drive task to take over. OpenSky pauses and says what it noticed. A finger resting on the touchpad or a nudged mouse does not count. Press **Continue**, or type or say **continue**, to carry on from the current screen.
- To tell a nudge from a takeover, OpenSky looks at the kind of input and how far the pointer moved. It never stores, logs or sends which key you pressed.
- **Stop** cancels the current run. It cannot undo actions already taken.
- **Change by text** in Drive. Pause, type in **Type a different task…** and press Enter or choose **Change task**. The old task stays stopped and the microphone stays off. In Guide, Dry Run and Background, use **Stop** before submitting another request.
- With **Quick voice** or **English commands**, ask for another site while listening. A new launch leaves existing tabs and playback alone. An explicitly named browser takes precedence.
- During a local English Drive task, say **actually, open my Downloads folder** to redirect it. After it finishes, you have 15 seconds to say **now find the newest PDF**. The switch happens at once. Choose **Finish listening** to end it early. Text tasks leave the microphone off.

## What can I say in local English mode?

| Example | What happens |
| --- | --- |
| Open files, open calculator, open settings | Launches an installed application locally. |
| Open Brave and play YouTube, open Chess.com in Brave | Opens a fixed address in Brave without clicks or a second spoken command. Quick voice ignores uncertain requests. |
| Scroll down, scroll up | Sends Page Down or Page Up to the focused window through Ubuntu. Works with typed Drive requests, Hands-free and Desktop + microphone. |
| Switch window, new tab, next tab, zoom in | Acts on the current window in Desktop + microphone mode. |
| Search YouTube | Waits for a query and asks you to confirm before opening the search. |
| Open Downloads and find the newest PDF | Shows the recognized task for confirmation before sending it to Codex. |
| Ask Codex | Lets you dictate and edit a request before sending it. |
| Pause or stop | Pauses listening or ends the session. During local voice pause, screen sharing stays on until stopped. |

Quick voice supports app and site launches, pause and stop. Use **Desktop + microphone** for the other commands. “Sky” is optional. Speak one instruction at a time. In Desktop + microphone mode, within eight seconds of scrolling, “again” repeats the page key and “a little more” scrolls two wheel steps at the pointer. Direct commands are English only. For local dictation, pick a language, speak one task and check the transcript before pressing Enter. This works in Drive, Guide, Dry Run and Background. Nearby people or audio from your speakers may trigger a command.

## Permissions and privacy

**Approve Drive once.** Choose one screen and allow keyboard and pointer control in Ubuntu. After a successful or paused task, OpenSky keeps the connection open while the sharing indicator is visible. The previous task's input channel, activity watcher and text recognition stop. Starting another task requires a new screen check. A running task has no time limit; between tasks the connection ends after 5 idle minutes. It also ends when you end sharing, change modes, lock the desktop or exit.

**End sharing** and **Ctrl+Alt+X** stop current access. For a different monitor or a clean start, use the settings icon → **Sharing permissions** → **Forget permissions**. This closes idle sharing and deletes saved OpenSky grants, including Freefall recipient choices. It does not change unrelated system permissions.

OpenSky asks Ubuntu to remember the screen selection across launches using the [RemoteDesktop portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html). If Ubuntu does not issue a token, the monitor changes or access is revoked, the picker may return. Freefall modes have separate screen and recipient approvals. A new provider or private app can prompt again. PID-based selections are never remembered.

Opening the window starts no capture. You decide whether to share. **Desktop only** never needs microphone access. In voice mode, the microphone starts after approval. Local speech recognition uses Silero VAD, Vosk and Whisper. OpenSky does not save recordings.

The entire chosen monitor is visible. Input goes to the focused window, which can be on another display. Keep credentials and private information out of view. Handle sign-in and permission prompts yourself.

For an approved Drive task, OpenSky passes your request, the current and requested screenshots, recognized text and the active window's accessible control names to Codex. Account limits and data settings apply. The app uses a temporary local socket and grants only that task’s screen observation and input tools. The background agent cannot start or resume a new sharing session through that socket. Each task loses its connection when it ends. The desktop session can stay connected for the next task. The app leaves your global Codex configuration unchanged.

Guide, Dry Run and Background use a separate capture session. Review the service disclosure and select the correct window in Ubuntu. Wayland cannot automatically hide password managers. Upstream Linux tasks pass the request as a process argument and use temporary local activity logs, which OpenSky removes on normal exit. The upstream client defaults to rejecting actions requiring additional confirmation. Stop the task and do those steps yourself. Do not rely on manual takeover in Background mode. Use **Stop** or **Ctrl+Alt+X**.

## Scope and credits

OpenSky adds a GTK frontend, direct Ubuntu control and local voice workflows around the optional [Freefall Linux client and planner](https://github.com/walidboulanouar/freefall/tree/v0.3.1/clients) by the Freefall contributors ([MIT license](https://github.com/walidboulanouar/freefall/blob/v0.3.1/LICENSE)). The separate installer verifies the pinned release checksum. No Freefall binary or model weights are stored in this repository.

The Linux integration is experimental. The macOS companion overlay, spoken replies, full-duplex live conversation and system-wide push-to-talk are not included. The Linux modes require a compatible app and a working accessibility or portal backend.

OpenSky is an independent project. It requires an active Ubuntu desktop. Other distributions, X11 and unattended use are untested.

## Licence

[MIT](LICENSE). The optional Fast Drive engine, [Freefall](https://github.com/walidboulanouar/freefall), is a separate MIT-licensed project that the installer downloads. Speech models are downloaded from their own projects under their own licences.
