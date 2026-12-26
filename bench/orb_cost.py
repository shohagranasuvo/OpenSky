"""What the floating assistant costs GNOME Shell: CPU per state and memory after heavy use.

    bench/isolated.sh bench/orb_cost.py
No screen recording runs here: it would copy every frame and hide the real numbers.
"""
import sys
sys.argv = sys.argv[:1]
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from orb_check import UUID, ROOT, Gio, activity_hub, nested, out, pump, usage  # noqa: E402


def memory(pid):
    text = Path(f"/proc/{pid}/smaps_rollup").read_text()
    return int(next(line.split()[1] for line in text.splitlines() if line.startswith("Pss_Anon"))) / 1024


shell = nested.Shell(out / "cost.log", extensions=[ROOT / "overlay/gnome" / UUID])
try:
    pid = shell.proc.pid
    shell.launch(str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "bench/backdrop.py"), str(out / "c.txt"))
    pump(3)
    shell.enable_extension(UUID)
    pump(2)
    print(f"INFO  not running        {usage(pid, 6):5.1f}% CPU")
    hub, owner, _ = activity_hub()
    pump(1)
    print(f"INFO  idle               {usage(pid, 6):5.1f}% CPU")
    hub.microphone("listening")
    hub.status("Listening…")
    pump(1)
    print(f"INFO  listening, silence {usage(pid, 6):5.1f}% CPU")
    import itertools
    import time
    levels = itertools.cycle((.1, .6, .9, .3, .7, .2))
    from orb_check import cpu
    before, start = cpu(pid), time.monotonic()
    while time.monotonic() - start < 6:
        hub.level(next(levels))
        pump(.07)
    print(f"INFO  listening, speech  {100 * (cpu(pid) - before) / 6:5.1f}% CPU")
    hub.microphone("off")
    hub.status("Connecting…")
    pump(1)
    print(f"INFO  thinking           {usage(pid, 6):5.1f}% CPU")

    def busy():
        for i in range(60):
            hub.task_started(f"Task {i} with a fairly long description", controlling=True)
            pump(.05)
            hub.action("started", "desktop_type", {})
            hub.action("completed", "desktop_type", {})
            hub.finished("finished", f"Result number {i} of the test run.")
            pump(.08)
        hub.publish("session.ready", "", state="IDLE")
        pump(6)
    busy()
    first = memory(pid)
    for _ in range(3):
        busy()
    print(f"INFO  shell memory after 60 tasks {first:.1f} MB, after 240 tasks {memory(pid):.1f} MB")
    print(f"INFO  idle again         {usage(pid, 6):5.1f}% CPU")
finally:
    shell.close()
