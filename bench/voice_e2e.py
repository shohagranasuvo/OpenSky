"""Hands-free voice in the real window, with spoken audio fed in at real speed.

    bench/isolated.sh -u bench/voice_e2e.py

Everything is real except the microphone (synthesized speech) and the last step of opening a
page, which is recorded instead of done. The recognizer is the on-device model.
"""
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import os  # noqa: E402
import nested  # noqa: E402
import tts  # noqa: E402

out = HERE / "results" / "voice-e2e"
out.mkdir(parents=True, exist_ok=True)
shell = nested.Shell(out / "shell.log")
os.environ.update(WAYLAND_DISPLAY=nested.DISPLAY, GDK_BACKEND="wayland")
os.environ.pop("DISPLAY", None)
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402
import continuous  # noqa: E402
import fastdrive  # noqa: E402
import interrupt  # noqa: E402
import model_info  # noqa: E402
import voice  # noqa: E402
import voice_window as vw  # noqa: E402

fastdrive.save_settings(onboarded=True)
model_info.save_model("voice_language", "en")
interrupt.shortcut("install")       # into the throwaway in-memory settings of this run
opened, results, spoken = [], [], []
said = threading.Condition()


def listen(_device, stop):
    """Silence with a little noise, and each phrase when the test says it, at real speed."""
    import random
    noise = b"".join(random.randint(-6, 6).to_bytes(2, "little", signed=True) for _ in range(1600))
    queue, due = b"", time.monotonic()
    while not stop():
        with said:
            if spoken and not queue:
                queue = spoken.pop(0)
        block, queue = (queue[:3200], queue[3200:]) if queue else (noise, b"")
        if block is not noise and not queue:
            listen.ended = time.monotonic()
        yield block.ljust(3200, b"\0")
        due += .1
        time.sleep(max(0, due - time.monotonic()))


mic = {"mic": {"name": "mic", "description": "Test microphone", "mute": False, "index": 1}}
vw.microphones = voice.microphones = lambda: dict(mic)
vw.pulse = lambda *_: "mic"
continuous.listen, continuous.check_device = listen, lambda _d: 1
voice.open_url = lambda url: opened.append((time.monotonic(), url))
voice.open_app = lambda name, url=None: opened.append((time.monotonic(), url or name)) 
app = Gtk.Application(application_id="org.opensky.Voice")
state = {}


def check(name, ok, detail=""):
    results.append(bool(ok))
    print("PASS" if ok else "FAIL", name, detail, flush=True)


def scenario():
    panel, partials, started = state["panel"], [], []
    show = panel.overlay.partial
    panel.overlay.partial = lambda text: (partials.append((time.monotonic(), text)), show(text))
    panel.start_job = lambda text, *a, **k: started.append((time.monotonic(), text))
    try:
        time.sleep(3)
        GLib.idle_add(panel.live_switch.set_active, True)
        deadline = time.monotonic() + 6
        while not getattr(panel.online_request, "ready", False) and time.monotonic() < deadline:
            time.sleep(.05)
        check("the hands-free switch starts listening", getattr(panel.online_request, "ready", False),
              panel.message.get_text())
        time.sleep(1)
        for phrase, target in (("Open Brave and go to Instagram", "https://www.instagram.com/"),
                               ("Go to my linked in profile", "https://www.linkedin.com/in/me/"),
                               ("Click the search box and type weather", None)):
            opened.clear(), partials.clear(), started.clear()
            audio = tts.speak(phrase)
            audio = audio if isinstance(audio, bytes) else audio.tobytes()
            begun = time.monotonic()
            with said:
                spoken.append(audio)
            deadline = begun + 12
            while not (opened or started) and time.monotonic() < deadline:
                time.sleep(.02)
            hit = opened or started
            check(f"“{phrase}” is carried out", hit and (opened[0][1] == target if target else
                                                         started[0][1].lower().startswith("click the search")),
                  hit[0][1] if hit else panel.message.get_text())
            if hit:
                wait = hit[0][0] - listen.ended
                check("  within 1.5 s of the last word", wait < 1.5, f"{wait:.2f} s")
                check("  words were shown while speaking", partials and partials[0][0] < listen.ended,
                      f"first after {partials[0][0] - begun:.2f} s: {partials[0][1]!r}" if partials else "none")
            time.sleep(1.5)
        # A pause in the middle of a sentence, as in the user's own history.
        opened.clear(), started.clear()
        for words, pause in (("Open", 1.2), ("YouTube", 0)):
            audio = tts.speak(words)
            with said:
                spoken.append(audio if isinstance(audio, bytes) else audio.tobytes())
            while spoken:
                time.sleep(.05)
            time.sleep(len(audio) / 32000 * (1 if isinstance(audio, bytes) else 2) + pause)
        deadline = time.monotonic() + 8
        while not (opened or started) and time.monotonic() < deadline:
            time.sleep(.02)
        check("“Open … YouTube” with a pause is one request", opened and opened[0][1] == voice.WEB["youtube"] and not started,
              (opened or started or [panel.message.get_text()])[0])
        GLib.idle_add(panel.live_switch.set_active, False)
        time.sleep(1.5)
        check("the switch stops listening", panel.online_request is None)
    except Exception as exc:
        check("scenario", False, repr(exc))
    GLib.idle_add(app.quit)


def activate(application):
    state["panel"] = vw.Panel(application)
    application.hold()
    state["panel"].window.present()
    threading.Thread(target=scenario, daemon=True).start()


app.connect("activate", activate)
try:
    app.run(None)
finally:
    fastdrive.BRAIN.close()
    shell.close()
print(f"SUMMARY {sum(results)}/{len(results)} passed")
sys.exit(not all(results))
