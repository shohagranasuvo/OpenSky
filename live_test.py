"""One-shot test of the local MCP server in a disposable Wayland text field."""
import asyncio
import base64
import io
import json
import os
import sys
import threading
from concurrent.futures import Future
from pathlib import Path

import gi
from PIL import Image
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent
runtime = f"/run/user/{os.getuid()}"
os.environ.setdefault("XDG_RUNTIME_DIR", runtime)
os.environ.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus")
os.environ.setdefault("WAYLAND_DISPLAY", "wayland-0")
os.environ["GDK_BACKEND"] = "wayland"
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

LEAD, TRAIL = (13, 169, 173), (190, 65, 155)


def locate(image):
    # Find the two colored squares bracketing our own test field.
    w, h = image.size
    small = image.resize((w // 4, h // 4)).convert("RGB")
    pixels = small.load()
    def matches(x, y, col):
        if not (0 <= x < small.width and 0 <= y < small.height):
            return False
        r, g, b = pixels[x, y]
        return abs(r-col[0]) + abs(g-col[1]) + abs(b-col[2]) < 60
    def centers(color):
        points = []
        for y in range(3, small.height - 3):
            for x in range(3, small.width - 3):
                if matches(x, y, color) and all(matches(x+i, y+j, color)
                                              for i in (-3,3) for j in (-3,3)):
                    points.append((x,y))
        if not points:
            return None
        return tuple(sorted(v)[len(v)//2] for v in zip(*points))
    a, b = centers(LEAD), centers(TRAIL)
    if a and b and b[0] - a[0] >= 35 and abs(a[1]-b[1]) <= 4:
        return {"x":2*(a[0]+b[0])+2, "y":2*(a[1]+b[1])+2}
    return None


def ui(fn):
    reply = Future()
    def run():
        try:
            reply.set_result(fn())
        except Exception as error:
            reply.set_exception(error)
        return False
    GLib.idle_add(run)
    return reply.result(timeout=3)


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def focused():
    widget = window.get_focus()
    return (window.is_active() and widget is not None and
            (widget == entry or widget.is_ancestor(entry)) and motion.contains_pointer())


async def test():
    config = StdioServerParameters(command=str(ROOT / ".venv/bin/python"),
                                    args=["-I",str(ROOT / "server.py")],cwd=ROOT)
    async with stdio_client(config) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            async def call(name, **params):
                result = await session.call_tool("desktop_"+name, params, read_timeout_seconds=120)
                if result.is_error:
                    raise RuntimeError(result.content[0].text)
                return result.content
            async def target():
                blocks = await call("screenshot")
                data = next(b.data for b in blocks if b.type == "image")
                with Image.open(io.BytesIO(base64.b64decode(data))) as image:
                    return locate(image)
            print("Requesting one-time sharing for the test window.", flush=True)
            try:
                await call("start")
                ui(lambda: status.set_text("Testing mouse and keyboard…"))
                ui(window.present)
                await asyncio.sleep(0.7)
                point = None
                for _ in range(6):
                    if cancelled.is_set():
                        raise RuntimeError("Window closed.")
                    point = await target()
                    if point:
                        break
                    await asyncio.sleep(0.6)
                require(point, "The two markers were not visible. No input sent.")
                print("PASS  Found test field in live screenshot", point, flush=True)
                await call("pointer", action="move", **point)
                for _ in range(12):
                    await asyncio.sleep(0.08)
                    if ui(motion.contains_pointer):
                        break
                print("Test window active and pointer inside field", ui(window.is_active),
                      ui(motion.contains_pointer), flush=True)
                require(ui(motion.contains_pointer), "Pointer missed the test field. No click sent.")
                print("PASS  Mouse moved over the test field.", flush=True)
                clicks.clear()
                require(not cancelled.is_set(), "Cancelled.")
                await call("pointer", action="left", **point)
                await asyncio.sleep(0.2)
                require(clicks.is_set() and ui(focused), "No focused click received. Skipping keyboard.")
                print("PASS  Test field received a left click and focus.", flush=True)
                require(ui(lambda: entry.get_text() == "" and focused()) and not cancelled.is_set(),
                        "Input field changed.")
                view = await call("type", text="hello ubuntu!", show_result=True)
                require(any(block.type=="image" for block in view),"No post-action image received.")
                await asyncio.sleep(0.25)
                require(ui(lambda: entry.get_text()=="hello ubuntu!"), "Typed text did not match.")
                print("PASS  Test field received 'hello ubuntu!'.", flush=True)
                require(ui(focused) and not cancelled.is_set(), "Focus changed.")
                await call("key", key="BackSpace")
                await asyncio.sleep(0.2)
                require(ui(lambda: entry.get_text()=="hello ubuntu"), "Backspace did not match.")
                print("PASS  Backspace removed the final character.", flush=True)
                require(ui(focused) and not cancelled.is_set(), "Focus changed.")
                scrolls.clear()
                await call("scroll",steps=1)
                await asyncio.sleep(0.35)
                require(scrolls.is_set(), "No scroll event received.")
                print("PASS  Test window received a scroll.", flush=True)
                state = json.loads((await call("observe",include_image=False))[0].text)
                ui(lambda: status.set_text("Cobalt Garden"))
                result = await call("observe",after_revision=state["revision"],wait_text="Cobalt Garden",
                                    timeout_s=12,include_image=False)
                update = json.loads(result[0].text)
                require(update["condition_met"] and update["lines"],"Missing new OCR label.")
                print("PASS  Live revision advanced and OCR found the new test label.",
                      state["revision"],"to",update["revision"],flush=True)
                ui(lambda: status.set_text("Move your mouse now"))
                ui(lambda: help_text.set_text("Move your pointer or touch the touchpad to pause."))
                paused = False
                for _ in range(80):
                    await asyncio.sleep(0.15)
                    info=(await call("status"))[0].text
                    if "Sharing is off" in info:
                        print("Sharing ended early.",flush=True)
                        return
                    if "Input paused" in info:
                        paused=True
                        print("PASS  Manual takeover detected.",flush=True)
                        break
                if not paused:
                    await call("pause")
                    print("Physical movement not detected. MCP pause requested.",flush=True)
                ui(lambda: status.set_text("Press Ctrl + Alt + X"))
                ui(lambda: help_text.set_text("Stop screen sharing with your keyboard."))
                for _ in range(70):
                    await asyncio.sleep(0.15)
                    if "Sharing is off" in (await call("status"))[0].text:
                        print("PASS  External stop detected.",flush=True)
                        break
                else:
                    print("Shortcut not confirmed. Ending sharing from the test.",flush=True)
            finally:
                await call("stop")
                require("Sharing is off" in (await call("status"))[0].text,"Unable to confirm stop.")
                print("PASS  Sharing stopped.", flush=True)


def run_test():
    try:
        asyncio.run(test())
        passed.set()
        message = "Passed. Sharing is off."
    except BaseException as err:
        while isinstance(err, BaseExceptionGroup):
            err = err.exceptions[0]
        print("STOP", str(err), flush=True)
        message = "Test stopped. Closing this window."
    def finish():
        status.set_text(message)
        GLib.timeout_add(2100, loop.quit)
        return False
    GLib.idle_add(finish)


if __name__ == "__main__":
    GLib.set_application_name("OpenSky desktop test")
    Gtk.init()
    loop = GLib.MainLoop()
    clicks, scrolls, cancelled, passed = (threading.Event() for i in range(4))
    window = Gtk.Window(title="OpenSky desktop test")
    window.set_resizable(False)
    def cancel(*_):
        cancelled.set()
        loop.quit()
        return True
    window.connect("close-request", cancel)
    style = Gtk.CssProvider()
    style.load_from_string("#lead {background-color:rgb(13,169,173);} #trail {background-color:rgb(190,65,155);} #test-status {font-size:22px; font-weight:bold;}")
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), style,
                                               Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=16)
    for margin in ("top","bottom","start","end"):
        getattr(box,"set_margin_"+margin)(28)
    window.set_child(box)
    status = Gtk.Label(label="Waiting for Ubuntu sharing permission…")
    status.set_name("test-status")
    status.set_size_request(490,44)
    box.append(status)
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
    box.append(row)
    entry = Gtk.Entry()
    entry.set_size_request(320, 54)
    entry.set_placeholder_text("Temporary test field")
    for name in ("lead","trail"):
        marker = Gtk.Box()
        marker.set_name(name)
        marker.set_size_request(54,54)
        row.append(marker)
        if name=="lead":
            row.append(entry)
    motion = Gtk.EventControllerMotion()
    gesture = Gtk.GestureClick()
    gesture.set_button(1)
    gesture.connect("pressed",lambda *_: clicks.set())
    scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
    scroll.connect("scroll", lambda *_: scrolls.set() or True)
    for ctrl in (motion,gesture,scroll):
        ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        entry.add_controller(ctrl)
    help_text=Gtk.Label(label="Keep this window visible. Wait for the mouse prompt.")
    box.append(help_text)
    window.present()
    threading.Thread(target=run_test,daemon=True).start()
    try:
        loop.run()
    finally:
        window.destroy()
    sys.exit(0 if passed.is_set() else 1)
