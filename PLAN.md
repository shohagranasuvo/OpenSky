# OpenSky roadmap: the Freefall architecture on Linux

OpenSky follows the architecture of [Freefall](https://github.com/walidboulanouar/freefall)
(MIT), whose macOS app is the reference for speed and experience. Freefall has three parts:

| Part | What it does | On Linux today |
|---|---|---|
| **Brain** (Python) | Planner, fast decision model, safety gate, instant commands, task list | Ships in the Freefall engine OpenSky installs (`install-engine.sh`) |
| **Client** | Streams the screen, posts input, reads accessibility | Freefall's headless Linux client: Dry-run, Background and Guide only |
| **App** | Voice, consent, companion, popover, settings | **Missing.** Freefall refuses Drive on Linux because no app gives consent |

OpenSky becomes that Linux app. It already owns the pieces an app needs: an approved
GNOME RemoteDesktop + ScreenCast session with a live PipeWire stream, precise pointer and
keyboard input, manual-takeover detection, AT-SPI element lists, voice, the activity
overlay and the top bar. OpenSky keeps its own name and design language; code taken from
Freefall keeps its MIT notice.

Why this is faster than OpenSky's classic Drive: classic Drive asks Codex for one tool
call at a time and sends a fresh screenshot each time the model wants to look (about
3 model round trips per click). The brain instead receives changed frames continuously,
runs each command line the moment it is written, answers simple requests ("scroll down",
"open Firefox", "again") with no model at all, keeps the planner process warm between
tasks, and sends quick yes/no checks to a decision model.

Accounts: the ChatGPT plan through the Codex CLI works with no API key and is the
default. API keys (Anthropic, OpenAI, Gemini, OpenRouter, DeepSeek) can be added in
**Settings → API keys**; they are stored in the login keyring and passed only to the local
brain process. A Claude Pro subscription is not an API key: Anthropic bills API use
separately.

Every phase is tested on a disposable nested GNOME desktop (`bench/isolated.sh`), never on
the user's screen, and is committed on its own.

---

## Phase 1: Fast Drive through the Freefall brain

Status: **done** (25 Dec 2026). Code: `fastdrive.py`, tests: `test_fastdrive.py`.

- [x] `fastdrive.py`: OpenSky speaks Freefall protocol v1 as the owner app
      (HMAC owner proof both ways, so Drive is allowed only for the brain OpenSky started;
      a client without the token is refused, tested against the real brain).
- [x] One warm brain per OpenSky run, loopback only, pre-started when OpenSky opens and
      stopped on quit. Restarted only when the planner or saved keys change.
- [x] Continuous screen: changed frames from the existing PipeWire stream, downscaled to
      at most 1280 px, JPEG, with frame metadata and capture times. Unchanged screens send
      a heartbeat once a second.
- [x] Executor: `click`, `double`, `move`, `drag`, `scroll`, `type`, `press`, `hold`,
      `release`, `wait`, `open` run through the approved portal session; results go back
      with posting times. Unknown lines fail closed. A 0.12 s settle after a line that
      changes the UI (a calculator dropped text typed in the same instant as Return).
- [x] Focus reports: the focused element from AT-SPI (role and name, never a value) goes
      to the brain's safety gate in `client.state`, so typing does not ask.
- [x] Safety: Stop and Ctrl+Alt+X send an `escape` nack; touching the mouse or keyboard
      sends a `user-input` nack and pauses. Brain confirmations (`confirm.request`) become
      overlay approvals (Approve / Reject); nothing is ever approved by a timeout.
- [x] Progress, replies and labels go to the window, top bar and activity overlay.
- [x] Settings: Drive engine (**Fast** or Classic) and **Planner and API keys** dialog
      (Anthropic, OpenAI, Gemini, OpenRouter, DeepSeek, stored in the login keyring, given
      only to the local brain process). Empty planner = ChatGPT plan through Codex.
- [x] Tests: 22 unit tests (lines, keys, executor, confirmations, settings, keyring
      timeout, real brain handshake and an instant command); nested-desktop benchmark
      with the real brain and ChatGPT plan; comparison with Classic.

Known gaps, moved to Phase 2: Freefall asks before Return or spaced text that follows a
`type` in the same turn, because without element tables (`ax.elements`) it cannot know
focus did not move. Expect about one Approve per task that types and presses Enter.

## Phase 2: Freefall's interface on GNOME (done)

- [x] Compact popover panel in the GNOME Shell overlay (Freefall's order, width 360):
      header with status, ask field with a talk button, the talk shortcut, a **Drive /
      Guide** switch, Task, Now, Answer, Recent, and Pause / Stop.
- [x] Companion pointer: Freefall's Drop flies (arc, tilt, trail) to where the next action
      lands (`computer.safety.started` targets), with Working / Thinking / Paused / Error
      states, then fades. It never takes a click.
- [x] Confirmation pill at the step, with a countdown, **Skip** and **Now**; no answer in
      time means no (approval never happens by itself). Cancel stays in the panel.
- [x] Guide drawings on the Fast engine (`draw` capability): box, highlight, circle,
      ellipse, line, curved arrow, stroke, pen, marker, numbered steps, labels, text,
      cards, the answer card, `point`, with ids, keep, erase and clear. Lines are read by
      Freefall's own parser; ink fades after 6 s like Freefall's DrawLayer.
- [x] Hold-to-talk: hold **Super+Alt+Space** (configurable in the extension's settings)
      and release to send. Wayland does not report a shortcut's release, so the extension
      watches the shortcut's modifiers. Pauses while holding do not end the clip.
      Speech goes through OpenSky's chosen voice model, not the brain's audio stream
      (that needs a realtime key; it moves to Live mode in Phase 4).

Moved to Phase 4: element tables (`ax.elements`, `click #N`). The brain only accepts them
with a target app (Private mode), so the known gap from Phase 1 stays until then.

## Phase 3: Onboarding and settings (done)

- [x] First-run setup (four steps, shown once; **Run setup again** in Settings): choose the
      planner (ChatGPT plan with Codex sign-in status and a **Sign in** button, Freefall's
      tested picks, or any `vendor:model` with its key), screen sharing explained with
      **Share screen now**, microphone choice with a two-second level test, and a real
      planner start ("Ready in 3.2 s").
- [x] Settings window (**Settings…** next to Drive engine):
  - **Models**: engine, planner list with Freefall's benchmark results
    (`model_picks.json`), ChatGPT sign-in, API keys in the keyring.
  - **Voice**: spoken replies on or off, test voice, how talking works.
  - **Shortcuts**: the overlay's six shortcuts, editable, with a modifier required.
  - **Privacy**: what leaves the computer, run-log folder, delete run logs, remove all
    keys, sharing permissions.
  - **Planner**: status (model, process, address, since), live output, **Restart**,
    copy output, open run logs. Never shows keys or the owner secret.
- [x] Spoken replies through Ubuntu's speech-dispatcher, off by default, local only. Text
      goes on stdin, Bangla gets a Bangla voice, long answers stop at a sentence, Stop
      silences it, and hands-free listening stays quiet so OpenSky never hears itself.

## Phase 4: Remaining Freefall features

- [x] Private mode (Settings > Privacy): the Fast session is bound to the app in front when
      the task starts. The overlay reports where windows are (Wayland tells no client);
      every frame is masked to that app's windows minus anything above them (black when
      unknown), clicks must land on its pixels, keys go only while it is in front, and no
      other app is opened. Window-only portal capture was measured and rejected: AT-SPI
      offsets and pointer events did not line up in a window stream on GNOME.
- [x] Per-app notes (Settings > App notes), stored by Freefall's own notes code in
      OpenSky's private folder; sent only while that app is in front.
- [x] History (Settings > History): the last 50 Fast tasks with result, timings, steps
      (typed text only as its length) and Freefall's six clocks per action; **Run again**.
- [x] Routines: saved, named requests, planned again on the current screen when run.
- [ ] Element tables (`ax.elements`): not shipped. GTK 4 reports widget positions about
      12 px off on Wayland while containers line up, so the table would mislead the
      planner's safety gate about what a click hits. Revisit when GTK fixes it. The one
      extra approval after typing then pressing Return stays until then.
- [ ] Recorded routines replayed without the model: Freefall records them only from
      element tables (above).
- [ ] Live mode (always-on realtime voice and screen): needs an OpenAI or Gemini realtime
      API key.
- [x] MCP: other AI apps give the running app whole tasks (`OpenSky --mcp-app`, `mcp_app.py`,
      `agent_door.py`), behind a switch in Settings > AI apps. See docs/mcp.md.

---

## Phase 1 results

Nested headless GNOME, same machine, same 7 tasks, ChatGPT plan (Drive model
gpt-6.3-astra), `bench/isolated.sh bench/run_drive.py [--engine fast]`, 25 Dec 2026.

| Task | Classic | Fast | Fast prompts |
|---|---:|---:|---:|
| type | 11.5 s | 15.3 s (incl. 3.2 s brain start) | 0 |
| calc | 13.4 s | 9.9 s | 1 |
| two-step | 12.1 s | 6.4 s | 1 |
| mode | 35.5 s | 15.9 s | 0 |
| menu | 29.8 s | 14.2 s | 0 |
| chain | 15.4 s | 10.5 s | 2 |
| click | 13.9 s | 5.5 s | 0 |
| **Total** | **131.5 s, 7/7** | **77.7 s, 7/7** | 4 |

- 41 % less time overall; 59 % less on the multi-step tasks (mode, menu, click).
- The first action comes 2.7–3.4 s after the request; lines run in 0.1–0.2 s each
  (four calculator clicks in 0.6 s).
- In the app the brain starts when OpenSky opens, so the 3.2 s start is not paid per task.
- Prompts were approved by the benchmark, standing in for the user; see the known gap above.

## Phase 2 results

Nested headless GNOME, 26 Dec 2026.

- Overlay check (`bench/overlay_check.py`): 36/36, including the companion landing on the
  target and fading, the pill's **Now** reaching OpenSky without opening the panel, ink
  drawn in its colour and removed by `clear`, hold-to-talk start/end through the virtual
  keyboard, and the popover's Guide switch.
- Fast benchmark with a Guide task added: 8/8 in 77.3 s. The Guide task ("Show me where
  the equals button is") answered and pointed at the button in 7.5 s and sent no input.
- Unit tests: 211 (6 skipped).

## Phase 3 results

26 Dec 2026. Unit tests: 220 (6 skipped), including the real brain's status and restart
for the Planner page. Every settings page and the first setup step were opened in the
nested desktop and checked by screenshot.

## Phase 4 results

26 Dec 2026, nested GNOME with the real planner (ChatGPT plan).

- Private mode: calculator task passed with a text editor open behind it; the frames sent
  had 0 bright pixels outside the calculator.
- App notes: a Calculator note ("end your final answer with PINEAPPLE") showed up in the
  answers while the calculator was in front.
- Fast benchmark (8 tasks incl. Guide): 8/8 after the Private-mode changes.
- Unit tests: 228 (6 skipped). Overlay check 36/36.

## Interface rebuild and reliability

- The window follows Freefall's popover: 360 px, one ask field, a hands-free row with the
  microphone, mode tabs, a live step card, recent tasks. It follows the desktop's light or
  dark style.
- Tasks that failed with `'NoneType' object has no attribute 'get_state_set'`: some apps
  report accessible children that do not exist. They are skipped.
- Tasks that paused by themselves: any event from a keyboard, mouse or touchpad used to count
  as a takeover, even a resting finger. `interrupt.Hand` now requires a key press, click, tap,
  scroll or real movement.
- ChatGPT sign-in: each click on the button started another `codex login`, which cancelled the
  one before. Now one at a time, never while signed in, with the state shown in the window.
- "Continue" resumes the last paused or failed task.
- Benchmarks give the planner its own home, so they no longer block a running OpenSky.

## Real-time voice, instant requests and approvals (26 Dec 2026)

- Hands-free refused to start: a constant for input events overwrote the stop shortcut's
  `KEY`. `bench/voice_e2e.py` now runs hands-free in the real window with spoken audio.
- Automatic voice uses Whisper Base English on this computer when the language is English:
  about 0.35 s a phrase (online: 2.8–4.6 s), recognized during the pause, with live captions.
  Bangla and automatic language still use online speech.
- Instagram, LinkedIn, ChatGPT, Gmail, WhatsApp and others, Google/YouTube searches, and
  chains of them ("open Brave and go to Instagram, then LinkedIn") open without the planner.
- No approvals (user's decision): every question from the planner is answered yes, and the
  classic engine's and task-switch questions are gone. The takeover pause and Ctrl+Alt+X stay.
- A harmless miss (wrong app name, OpenSky in front) makes the planner look again instead of
  ending the task.
- The capsule leaves with OpenSky.
- Planner time is still 2.5–4 s to the first action and about 3 s a round on the ChatGPT plan.
- No time limit on a running task: Freefall's 2 minutes and 10 rounds, the classic engine's
  30 minutes and the 30-minute screen access no longer end one (`bench/run_drive.py long`).

## Floating assistant and redesign (26 Dec 2026)

- Lifecycle: closing the window hides it while the tray icon or the circle can bring it back;
  Quit tells the overlay first, then ends the tray, planner, voice and input processes. The same
  path handles SIGTERM. A relaunch during quit starts afterwards. `bench/lifecycle.py` 23/23.
- The top capsule is gone. `orb.js` draws a 56 px glass circle with live blur that opens into a
  capsule, and a panel. `bench/orb_check.py` 20/20 dark and light.
- `overlay_window.py` is the same circle for desktops without GNOME Shell: 27/27 on X11 in dark
  and light. The layer-shell path (KDE, Sway, Hyprland) has not run on such a desktop yet.
  It needs `python3-gi-cairo`; without that package the old window could not draw its waveform.
- One set of design tokens (`theme.py`, `sky.css`) for the window, settings and setup.
- Raising the window from the tray or circle goes through the extension: GNOME otherwise only
  shows "OpenSky is ready".
- Idle cost of the circle is within the noise of the shell's own; 240 tasks added 2–3 MB.
- Not checked: tasks planned by a real model (the ChatGPT account was out of credits), so
  `mcp_e2e.py` ran with its scripted planner (15/15). `voice_e2e.py` 11/11, unit tests 257.

## AI connection (26 Dec 2026)

- Changing the ChatGPT account was impossible: `codex login` signs out first, so OpenSky refused
  to start it while signed in. `connections.py` now uses `codex app-server`, which keeps the
  account until the new sign-in is complete and also reports email, plan, limits and credits.
- API keys only said "Saved". They are now checked with their service (free) when saved and when
  the page opens, and **Test** sends one tiny request. OpenRouter's model list is public, so its
  key is checked at `/key`.
- `bench/connection_check.py` 14/14 dark and light with made-up accounts. All five services gave
  the expected answer to an invalid key. `mcp_e2e.py` 15/15 with the real planner.
- Not done here: completing a sign-in with a second real account, and a valid key of each service.

### Your own server (26 Dec 2026)

- `openai-compatible:<model>` with a saved address (https, or this computer) and an optional key.
  The planner gets that key only when it plans with that server.
- Test sends a small red picture: a model that cannot name the colour is not offered as working.
- `bench/connection_check.py` 22/22 and `bench/server_check.py` 4/4, both with a stand-in server.
- Not done here: a run with a real online GPU or a valid key of NVIDIA, Groq, Hugging Face or Mistral.

## Whole-project review from real use (26 Dec 2026)

Based on the last 50 saved tasks and 390 logged planner steps.

- The design stays. The model took 2,133 s of those steps, the gaps between them 4 s. Speed comes from
  not asking the model, not from faster plumbing.
- Default model against `gpt-6-luna`, five Drive tasks, two runs each: 10/10 and 6/10. Luna is
  faster but less accurate, so the default stays.
- Unfinished sentences ("Open", "Go to my") went to the planner, 5 s each. `continuous.py` now waits
  up to 3 s for the rest and recognizes both halves as one sentence.
- Installed apps open by exact name, "Go to Brave" and "Minimize all apps" run without the planner.
- A mouse had to move only 25 counts to pause a task. It is now 80, measured as distance, not trembling.
- A unit test saved its task in the user's own history. Planner logs grew without limit: now 100 are kept.
- Known: the planner's parser refuses `scroll X Y DY`, about 1 step in 100. It retries by itself.

## Release 1.0.0 (26 Dec 2026)

- One installer file holds the app (`release.sh`, `installer-head.sh`); `install.sh` does the rest in six steps and no
  longer runs the test suites on a user's computer.
- `connect_apps.py` connects seven AI apps with one click or `OpenSky --connect`.
- The dock showed a grey icon because the launcher did not name the window (`StartupWMClass`), and an old
  icon index hid ours. New icon in `icons/`.
- MIT licence.

## 1.1.0: thinking levels and Antigravity (26 Dec 2026)

- Thinking level for ChatGPT (from Codex's own model list), Antigravity, own servers and LM Studio. The engine cannot
  pass one to the API-key vendors. One real task: 11.1 s at Low, 14.7 s at Extra high.
- Antigravity runs as the agent (`antigravity.py`), never as a model behind the fast engine: its terms forbid "a raw
  model proxy for an external agent loop". `agy acp` was rejected: it ignores `--settings`, so the user's own
  "always proceed" would let text on the screen run commands. Headless mode honours the lockdown.
- `agy conversations clean` leaves the screenshots in `brain/<id>`; `forget()` removes that folder.
- No Claude plan sign-in: Anthropic's terms do not permit it in other apps.
- Never run the real `agy` without the login keyring: it then ignores the keyring for an hour.

### Words nobody said (26 Dec 2026)

- "Continue" once opened a bead shop: Whisper Base English turned unclear audio into a video-subtitle line. Reproduced
  with plain synthetic noise (3 of 60 clips), at up to 91% confidence, so only the wording can tell. `speech_models.invented`.
- "All right" and "Go ahead" were run as new tasks and lost the paused one. Small talk is now ignored, "go ahead" resumes.
