"""Run real Drive tasks (Codex planner + OpenSky tools) on a nested headless desktop.

    dbus-run-session -- .venv/bin/python -I bench/run_drive.py [--effort low] [--model M] [case ...]
    bench/isolated.sh bench/run_drive.py --engine fast [--planner vendor:model] [case ...]

Each case launches a fresh app, runs one background.Job with the app's real
code path, then checks the final screen with Tesseract. Results go to
bench/results/<timestamp>/ (events.json, <case>.jpg). Uses your Codex account.
"""
import argparse
import contextlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import nested  # noqa: E402

CASES = {
    "type": dict(app=["gnome-text-editor", "--new-window"], wait=4,
                 task="Type Ocean 42 in the text editor and check the text without saving.",
                 expect=["Ocean 42"]),
    "calc": dict(app=["gnome-calculator"], wait=3,
                 task="Use the calculator to compute 12 times 7 and tell me the result.",
                 expect=[r"(?<![\d.])84(?![\d.])"]),
    "two-step": dict(app=["gnome-text-editor", "--new-window"], wait=4,
                     task="In the text editor type hello on the first line, press Enter, then type world.",
                     expect=["hello", "world"]),
    "mode": dict(app=["gnome-calculator"], wait=3,
                 task="Switch the calculator to Advanced mode.",
                 expect=["Advanced"]),
    "menu": dict(app=["gnome-text-editor", "--new-window"], wait=4,
                 task="Open the text editor's keyboard shortcuts window from its main menu.",
                 expect=[r"shortcuts|New window|Copy and Paste"]),
    "chain": dict(app=["gnome-calculator"], wait=3,
                  task="In the calculator compute 15% of 240, then multiply that result by 3. Tell me the final number.",
                  expect=[r"(?<![\d.])108(?![\d.])"]),
    # Overwrites what is there without asking: the request is the permission.
    "discard": dict(app=["gnome-text-editor", "--new-window"], wait=4, prepare="Draft 77",
                    task="Delete all the text in the text editor and type Clean 88 instead.",
                    expect=["Clean 88"]),
    # Longer than Freefall's own limits (2 minutes, 10 rounds). Run with --timeout 400.
    "long": dict(app=["gnome-text-editor", "--new-window"], wait=4,
                 task="In the text editor type the numbers 1 to 14, each on its own line. Do one number per turn: "
                      "type it, wait 8 seconds, look at the screen, and only then type the next one.",
                 expect=[r"\b13\b", r"\b14\b"]),
    # Guide (Fast engine only): show, never act. Passes when it drew and sent no input.
    "guide": dict(app=["gnome-calculator"], wait=3, mode="guide",
                  task="Show me where the equals button is in the calculator.", expect=[]),
    # Private mode (Fast + --private): the text editor stays open behind the calculator and
    # must never appear in a frame; the task must still finish in the calculator.
    "private": dict(app=["gnome-calculator"], also=["gnome-text-editor"], wait=3, private=True,
                    task="Use the calculator to compute 12 times 7 and tell me the result.", expect=[r"\b84\b"]),
    # Per-app notes (Fast): a note for Calculator reaches the model only while it is in front.
    "notes": dict(app=["gnome-calculator"], wait=3, note=("Calculator", "End your final answer with the word PINEAPPLE."),
                  task="Use the calculator to compute 6 times 7 and tell me the result.", expect=[r"\b42\b"],
                  answer=["PINEAPPLE"]),
    "click": dict(app=["gnome-calculator"], wait=3,
                  task="Click the 9 button, then the plus button, then 4, then equals in the calculator.",
                  expect=[r"(?<![\d.])13(?![\d.])"]),
}


def ocr(path):
    """Read the final screen at 2x so small monospaced text is not missed."""
    from PIL import Image
    from vision import LANG, TESS
    big = Path(path).with_suffix(".2x.png")
    with Image.open(path) as image:
        image.resize((image.width * 2, image.height * 2), Image.LANCZOS).save(big)
    try:
        return subprocess.run([str(TESS), str(big), "-", "--tessdata-dir", str(LANG), "-l", "eng",
                               "--psm", "11"], capture_output=True, text=True).stdout
    finally:
        big.unlink(missing_ok=True)


def private_leak(job, events):
    """Share of bright pixels outside the target app's windows in the last frame sent."""
    import io
    import elements
    from PIL import Image
    frames = getattr(job, "frames", None)
    if not frames or not frames.last or not getattr(job, "target", None):
        return None
    image = Image.open(io.BytesIO(frames.last[1])).convert("L")
    mask = elements.private_mask(job.target["pid"], image.size)
    if mask is None:
        return None
    outside = Image.composite(Image.new("L", image.size, 0), image, mask)
    bright = sum(1 for v in outside.getdata() if v > 40)
    Path(HERE / "results" / "private-frame.jpg").write_bytes(frames.last[1])
    return round(bright / (image.width * image.height), 5)


def run_case(name, case, shell, out, args):
    import background

    shell.reset()
    if case.get("also"):
        shell.launch(*case["also"])
        time.sleep(case["wait"])
    app = shell.launch(*case["app"])
    time.sleep(case["wait"])
    if case.get("prepare"):
        typer = nested.NestedSession()
        typer.start()
        typer.type_text(case["prepare"])
        typer.close()
        time.sleep(1)
    session = nested.NestedSession()
    session.start()
    events = []
    t0 = time.monotonic()

    def emit(kind, value):
        events.append((round(time.monotonic() - t0, 2), kind, str(value)[:300]))
        if kind not in ("progress", "action") or args.verbose:
            print(f"  {events[-1][0]:6.2f}s {kind}: {str(value)[:110]}", flush=True)

    if args.engine == "fast":
        import fastdrive
        fastdrive.save_settings(private=bool(case.get("private")))
        if case.get("note"):
            fastdrive.freefall_parser(fastdrive.BRAIN.engine)
            from freefall.app_notes import AppNotes
            store = AppNotes.in_data_dir(fastdrive.notes_dir())
            store.clear()
            store.add(*case["note"])
        job = fastdrive.FastJob(case["task"], emit, mode=case.get("mode", "drive"))
        if args.planner:
            fastdrive.provider_spec = lambda _model="": args.planner
    else:
        job = background.Job(case["task"], emit)
    if args.model:
        job.model = args.model
    job.desktop = session
    raw = job.event

    def traced(event):
        with open(out / f"{name}.raw.jsonl", "a") as dump:
            dump.write(json.dumps([round(time.monotonic() - t0, 2), event])[:4000] + "\n")
        item = event.get("item") or {}
        label = event.get("type", "") + ":" + str(item.get("type", "")) + ":" + str(item.get("tool", ""))
        events.append((round(time.monotonic() - t0, 2), "raw", label))
        return raw(event)

    if args.engine != "fast":
        job.event = traced
    original = background.command

    def command(directory, model=None, _effort=""):
        cmd = original(directory, model)
        extra = [f'model_reasoning_effort="{args.effort}"'] if args.effort else []
        extra += args.set
        for value in extra:
            cmd = [*cmd[:-1], "-c", value, cmd[-1]]
        return cmd

    background.command = command
    worker = threading.Thread(target=job.run)
    worker.start()
    worker.join(args.timeout)
    if worker.is_alive():
        job.cancel.set()
        worker.join(10)
    background.command = original
    elapsed = round(time.monotonic() - t0, 2)
    session.close()
    check = nested.NestedSession()
    check.start()
    data = check.capture.picture()[0]
    shot = out / f"{name}.jpg"
    shot.write_bytes(data)
    check.close()
    text = ocr(shot)
    ok = all(re.search(e, text, re.I) for e in case["expect"])
    if case.get("answer"):
        said = " ".join(str(e[2]) for e in events if e[1] == "finished")
        ok = ok and all(re.search(e, said) for e in case["answer"])
    if case.get("private"):
        leak = private_leak(job, events)
        ok = ok and leak is not None and leak < 0.002
        events.append((elapsed, "private", f"pixels outside the app in sent frames: {leak}"))
    if case.get("mode") == "guide":
        drew = sum(e[1] == "draw" for e in events)
        acted = [line for line, outcome in getattr(job, "lines", []) if outcome == "ok"]
        ok = drew > 0 and not acted
        events.append((elapsed, "guide", f"{drew} drawings, input lines run: {acted}"))
    with contextlib.suppress(ProcessLookupError):
        os.killpg(app.pid, 15)  # only the app this run started, in the nested session
    app.wait(5)
    time.sleep(.5)
    actions = sum(e[1] == "action" and e[2].startswith("('started'") for e in events)
    return dict(case=name, ok=ok, final=events[-1][1] if events else "none", seconds=elapsed,
                timings=getattr(job, "timings", {}),
                steps=actions if args.engine == "fast" else
                sum(e[1] == "raw" and e[2].startswith("item.started:mcp_tool_call") for e in events),
                result=events[-1][2] if events else "", events=events)


def start_window_reports(shell, uuid):
    """Private mode needs the overlay's window reports: enable it and answer as OpenSky."""
    import threading
    from gi.repository import Gio, GLib
    import activity
    import elements
    import fastdrive
    shell.enable_extension(uuid)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    Gio.bus_own_name_on_connection(bus, "org.opensky.Voice", Gio.BusNameOwnerFlags.NONE, None, None)
    hub = activity.Hub(bus, lambda action, arg: (elements.report_windows(arg), "") if action == "window"
                       else (True, ""))
    threading.Thread(target=GLib.MainLoop().run, daemon=True).start()
    return hub


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="*", default=list(CASES))
    parser.add_argument("--effort", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--set", action="append", default=[], help="extra codex -c key=value")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--engine", choices=("classic", "fast"), default="classic")
    parser.add_argument("--planner", default="", help="Fast engine planner, e.g. chatgpt:gpt-5.5")
    parser.add_argument("--timeout", type=float, default=240)
    args = parser.parse_args()
    out = HERE / "results" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    private = any(CASES[name].get("private") or CASES[name].get("note") for name in args.cases)
    uuid = "opensky-activity@opensky.local"
    shell = nested.Shell(out / "shell.log", extensions=[HERE.parent / "overlay/gnome" / uuid] if private else ())
    if private:
        start_window_reports(shell, uuid)
    if args.engine == "fast":
        import fastdrive  # the engine lives in the real data folder, not the throwaway one
        fastdrive.save_settings(effort=args.effort)
        fastdrive.BRAIN = fastdrive.Brain(Path.home() / ".local/share/opensky-engines/freefall-v0.3.1")
    results = []
    try:
        for name in args.cases:
            print(f"== {name}: {CASES[name]['task']}", flush=True)
            try:
                results.append(run_case(name, CASES[name], shell, out, args))
            except Exception as exc:
                results.append(dict(case=name, ok=False, final="error", seconds=0, steps=0,
                                    result=repr(exc)))
            r = results[-1]
            print(f"   -> {'PASS' if r['ok'] else 'FAIL'} {r['final']} {r['seconds']}s "
                  f"{r['steps']} steps {r.get('timings', '')} | {r['result'][:120]}", flush=True)
    finally:
        if args.engine == "fast":
            import fastdrive
            (out / "brain.log").write_text(fastdrive.BRAIN.tail(20000))
            fastdrive.BRAIN.close()
        shell.close()
    (out / "events.json").write_text(json.dumps(dict(args=vars(args), results=results), indent=1))
    passed = sum(r["ok"] for r in results)
    total = sum(r["seconds"] for r in results)
    print(f"SUMMARY {passed}/{len(results)} passed, {total:.1f}s total, "
          f"engine={args.engine} effort={args.effort or 'default'} set={args.set} model={args.model or 'default'} -> {out}")


if __name__ == "__main__":
    main()
