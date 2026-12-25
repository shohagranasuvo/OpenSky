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

## Phase 2: Freefall's interface on GNOME

- [ ] Element tables (`ax.elements`, `click #N`, `type #N`) from AT-SPI, so the gate
      knows planned focus and stops asking before Return after typing.
- [ ] Compact popover-style panel: ask field, Dry-run / Background / Drive / Guide switch,
      running task with finished steps, waiting step and Stop.
- [ ] Companion pointer in the GNOME Shell overlay: shows where the next action lands
      (`computer.safety.started` targets), flies between steps, states Idle, Listening,
      Thinking, Working, Paused, Error, Done.
- [ ] Confirmation pill with countdown, **Cancel** and **Now** (approval still never
      happens by itself).
- [ ] Guide drawings: point, circle, arrow, highlight, answer card (`draw` capability).
- [ ] Hold-to-talk shortcut (configurable) streaming audio to the brain as PCM16 24 kHz,
      with partial transcripts and early start.

## Phase 3: Onboarding and settings

- [ ] First-run onboarding: pick a model (ChatGPT sign-in through Codex, or paste a key),
      screen-share consent, microphone, a dry run with an instant command.
- [ ] Settings pages: Models (any `vendor:model`, best tested model by default), Voice
      (speak replies, voice stays on this computer, language), Shortcuts, Privacy.
- [ ] Spoken replies (local text-to-speech, off by default).
- [ ] Brain diagnostics: status, log location, restart.

## Phase 4: Remaining Freefall features

- [ ] Private mode: capture and act on one app only.
- [ ] Per-app notes, memory, history with replay, saved routines.
- [ ] Six-clock timing logs and a replay table in the app.
- [ ] Live mode (always-on realtime voice and screen, needs a Gemini or OpenAI key).
- [ ] MCP: expose the brain to other agents with the same safety gate.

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
