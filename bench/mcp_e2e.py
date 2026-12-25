"""Another AI app gives OpenSky tasks: a real MCP client, the real server (OpenSky --mcp-app), the
real window and the real planner, on a disposable nested GNOME Shell.

    bench/isolated.sh -u bench/mcp_e2e.py              # uses your planner account
    bench/isolated.sh -u bench/mcp_e2e.py --stand-in   # no AI: a scripted planner that really types
"""
import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import nested  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters  # noqa: E402

out = HERE / "results" / "mcp-e2e"
out.mkdir(parents=True, exist_ok=True)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


def stand_in(fastdrive):
    """Replace only the planner's thinking. The session, input, pausing and reporting stay real."""
    fastdrive.BRAIN.ensure = lambda *_: ("", "")

    def converse(self, session, _url, _token):
        lines = [f"{n}\n" for n in range(1, 61)] if "1 to 60" in self.task else ["Ocean 42"]
        for line in lines:
            if self.cancel.is_set() or self.pause.is_set():
                return
            self.progress("Working")
            session.screenshot()
            self.emit("action", ("started", "desktop_type", {}))
            session.type_text(line.strip())
            self.lines.append([f"type {line.strip()}", "ok"])
            if len(lines) > 1:
                self.cancel.wait(1)
        self.completed, self.result = True, "Typed Ocean 42 in the text editor."
    fastdrive.FastJob.converse = converse


def main():
    shell = nested.Shell(out / "shell.log")
    os.environ.update(WAYLAND_DISPLAY=nested.DISPLAY, GDK_BACKEND="wayland")
    os.environ.pop("DISPLAY", None)
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk
    import fastdrive
    import interrupt
    import voice_window
    # The nested session's own bus and folders, never the user's: the client must pass them on.
    server = StdioServerParameters(command=str(ROOT / "OpenSky"), args=["--mcp-app"], env=dict(os.environ))
    interrupt.shortcut("install")
    fastdrive.save_settings(onboarded=True)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def owner():
        try:
            return bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                 "GetConnectionUnixProcessID", GLib.Variant("(s)", ("org.opensky.Voice",)),
                                 None, Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
        except GLib.Error:
            return 0

    async def use(client, tool, progress=None, **arguments):
        reply = await client.call_tool(tool, arguments, progress_callback=progress)
        text = "\n".join(part.text for part in reply.content)
        print(f"    {tool}: {'ERROR ' if reply.is_error else ''}{text[:170]!r}", flush=True)
        return reply.is_error, text

    async def closed_app():
        async with Client(server) as client:
            names = sorted(tool.name for tool in (await client.list_tools()).tools)
            check("tools listed", names == ["opensky_continue", "opensky_run", "opensky_status", "opensky_stop"], names)
            error, text = await use(client, "opensky_run", task="Open the calculator")
            check("refused until the user allows it", error and "AI apps" in text and not owner())
            fastdrive.save_settings(agents=True)
            error, text = await use(client, "opensky_run", task="Open the calculator")
            check("opens OpenSky by itself and does the task", not error and text.startswith("FINISHED") and owner(), text)
    asyncio.run(closed_app())
    pid = owner()
    if pid and pid != os.getpid():
        subprocess.run(["kill", str(pid)], check=False)
    while owner():
        time.sleep(.2)

    fastdrive.BRAIN = fastdrive.Brain(Path.home() / ".local/share/opensky-engines/freefall-v0.3.1")
    if "--stand-in" in sys.argv:
        stand_in(fastdrive)
        print("NOTE: scripted stand-in planner, no AI", flush=True)
    app = Gtk.Application(application_id="org.opensky.Voice")
    state = {}

    def on_main(fn):
        done, box = threading.Event(), []
        GLib.idle_add(lambda: (box.append(fn()), done.set(), False)[2])
        done.wait(10)
        return box[0] if box else None

    def share():
        if on_main(lambda: state["panel"].grant) is None:
            desk = nested.NestedSession()
            desk.start()
            on_main(lambda: state["panel"].hold_access(desk))

    async def open_app():
        panel = state["panel"]
        editor = shell.launch("gnome-text-editor", "--new-window")
        await asyncio.sleep(4)
        share()
        async with Client(server) as client:
            seen = []

            async def progress(_done, _total, message):
                seen.append(message)
            error, text = await use(client, "opensky_run", progress, task="Type Ocean 42 in the text editor",
                                    wait_seconds=90)
            check("a real task finishes with a result", not error and text.startswith("FINISHED"), text)
            check("progress arrives while it works", len(seen) >= 2, seen[:4])
            eye = nested.NestedSession()
            eye.start()
            (out / "typed.jpg").write_bytes(eye.capture.picture()[0])
            eye.close()
            share()
            long = "In the text editor type the numbers 1 to 60, each on its own line, one per turn, waiting 5 seconds between them."
            error, text = await use(client, "opensky_run", task=long, wait_seconds=8)
            check("a long task keeps running after the wait", not error and text.startswith("STILL RUNNING"), text)
            error, text = await use(client, "opensky_run", task="Open the calculator")
            check("a second task is refused meanwhile", error and "already working" in text)
            started = time.monotonic()
            error, text = await use(client, "opensky_stop")
            check("stop works", not error and text.startswith("STOPPED"), f"{time.monotonic() - started:.1f}s")
            check("nothing keeps running", on_main(lambda: panel.job is None))
            share()

            await use(client, "opensky_run", task=long, wait_seconds=6)
            on_main(lambda: panel.job.pause.set())      # what moving the mouse does
            _error, text = await use(client, "opensky_status", wait_seconds=10)
            check("the user taking over is reported", text.startswith("PAUSED"), text)
            error, text = await use(client, "opensky_continue", wait_seconds=6)
            check("continue picks it up", not error and text.startswith("STILL RUNNING"), text)
            await use(client, "opensky_stop")
            share()

            call = asyncio.create_task(client.call_tool("opensky_run", {"task": long, "wait_seconds": 60}))
            await asyncio.sleep(8)
            call.cancel()                       # Esc in the AI app
            await asyncio.gather(call, return_exceptions=True)
            await asyncio.sleep(3)
            check("cancelling the call stops the task", on_main(lambda: panel.job is None))
            share()

            on_main(lambda: panel.start_job(long))  # the user's own task
            await asyncio.sleep(3)
            _error, text = await use(client, "opensky_status")
            check("the user's own task stays private", "busy" in text and "numbers" not in text, text)
            await use(client, "opensky_stop")
            await asyncio.sleep(1)
            check("and cannot be stopped", on_main(lambda: panel.job is not None))
            on_main(panel.stop_job)
            await asyncio.sleep(3)
        try:
            bus.call_sync("org.opensky.Voice", "/org/opensky/Agent", "org.opensky.Agent", "Status", None, None,
                          Gio.DBusCallFlags.NONE, 3000, None)
            other = subprocess.run(["gdbus", "call", "--session", "--dest", "org.opensky.Voice", "--object-path",
                                    "/org/opensky/Agent", "--method", "org.opensky.Agent.Run", "Open the calculator"],
                                   capture_output=True, text=True, timeout=10).stdout
        except GLib.Error as exc:
            other = str(exc)
        check("other programs are refused", "Only OpenSky" in other, other.strip()[:90])
        editor.kill()

    def scenarios():
        try:
            asyncio.run(open_app())
        except BaseException as exc:
            check("scenario error", False, repr(exc))
        on_main(lambda: (state["panel"].end_access(), state["panel"].agent.close()))
        GLib.idle_add(lambda: (app.release(), app.quit(), False)[2])

    def activate(application):
        state["panel"] = voice_window.Panel(application)
        application.hold()
        state["panel"].window.present()
        threading.Thread(target=scenarios, daemon=True).start()
    app.connect("activate", activate)
    try:
        app.run(None)
    finally:
        fastdrive.BRAIN.close()
        shell.close()
    print(f"SUMMARY {sum(results)}/{len(results)} passed -> {out}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
