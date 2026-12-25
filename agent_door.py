"""The door other AI apps use to give the running OpenSky app a task.

mcp_app.py (the MCP server an AI app starts) calls this object over the session bus. It is shut
until the user turns on Settings > AI apps, answers only that server, and only ever reports or
stops the task an AI app started: never the user's own.
"""
import json
import os
from pathlib import Path

from gi.repository import Gio, GLib

import fastdrive

PATH = "/org/opensky/Agent"
INTERFACE = "org.opensky.Agent"
SERVER = Path(__file__).resolve().with_name("mcp_app.py")
METHODS = ("Run", "Status", "Stop", "Continue")
XML = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="Run"><arg type="s" name="task" direction="in"/><arg type="s" name="reply" direction="out"/></method>
    <method name="Status"><arg type="s" name="reply" direction="out"/></method>
    <method name="Stop"><arg type="s" name="reply" direction="out"/></method>
    <method name="Continue"><arg type="s" name="reply" direction="out"/></method>
  </interface>
</node>"""
SHUT = "The user has not allowed AI apps to use OpenSky. Ask them to turn it on in OpenSky: Settings > AI apps."
MAX_TASK = 4000
ACTIVE = ("connecting", "running")


class Refused(Exception):
    pass


def is_server(pid):
    """The caller is this user's own copy of the OpenSky MCP server."""
    try:
        folder = Path(f"/proc/{pid}")
        words = (folder / "cmdline").read_bytes().decode(errors="replace").split("\0")
        return folder.stat().st_uid == os.getuid() and str(SERVER) in words[1:3]
    except OSError:
        return False


class Door:
    """Lives in the app's main thread, next to the window."""

    def __init__(self, panel, connection):
        self.panel, self.connection = panel, connection
        self.state, self.task, self.result, self.steps, self.job = "idle", "", "", 0, None
        self.registration = 0
        if connection is not None:
            try:
                info = Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
                self.registration = connection.register_object(PATH, info, self._call, None, None)
            except (GLib.Error, TypeError):
                pass

    def close(self):
        if self.registration:
            self.connection.unregister_object(self.registration)
            self.registration = 0

    def _call(self, connection, sender, _path, _interface, method, params, invocation):
        def reply_to(caller, result):
            try:
                pid = caller.call_finish(result).unpack()[0]
            except GLib.Error:
                pid = 0
            try:
                if not is_server(pid):
                    raise Refused("Only OpenSky's own MCP server may call this.")
                reply = self.handle(method, *params.unpack())
            except Refused as exc:
                reply = {"error": str(exc)}
            except Exception as exc:        # a request must never crash OpenSky
                reply = {"error": str(exc)[:200] or "OpenSky could not do that."}
            invocation.return_value(GLib.Variant("(s)", (json.dumps(reply),)))
        connection.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                        "GetConnectionUnixProcessID", GLib.Variant("(s)", (sender,)), GLib.VariantType("(u)"),
                        Gio.DBusCallFlags.NONE, 1000, None, reply_to)

    def handle(self, method, *args):
        if not fastdrive.settings()["agents"]:
            raise Refused(SHUT)
        if method not in METHODS:
            raise Refused("Unknown request.")
        return getattr(self, method.lower() if method != "Continue" else "go_on")(*args)

    # ---- requests ----------------------------------------------------------------------
    def run(self, task):
        from voice import direct_requests
        panel = self.panel
        task = " ".join(task.split())
        if not task or not task.isprintable():
            raise Refused("Give the task in words.")
        if len(task) > MAX_TASK:
            raise Refused(f"The task is too long. Use at most {MAX_TASK} characters.")
        if panel.closing:
            raise Refused("OpenSky is closing.")
        if panel.job or panel.requesting:
            raise Refused("OpenSky is already working on a task. Wait for it to end, or stop it if it is yours.")
        if panel.paused_job and panel.paused_job is not self.job:
            raise Refused("The user paused a task of their own in OpenSky. Ask them to finish or dismiss it first.")
        if panel.current is not None or panel.task.get_visible() or (
                panel.online_request is not None and not panel.live()):
            raise Refused("The user is giving OpenSky a voice request. Try again in a moment.")
        if panel.mode.get_selected() != 0:
            raise Refused("OpenSky is not in Drive mode. Ask the user to switch it to Drive.")
        self.state, self.task, self.result, self.steps, self.job = "connecting", task, "", 0, None
        panel.paused_job = None
        target = direct_requests(task)
        if target:
            self.state, self.result = panel.open_for_agent(target, task)
            return self.status()
        panel.start_job(task)
        if self.state == "connecting" and not panel.job and not panel.requesting:
            self.state, self.result = "failed", panel.message.get_text() or "OpenSky could not start the task."
        return self.status()

    def status(self):
        busy = bool(self.panel.job or self.panel.requesting)
        reply = {"state": self.state, "task": self.task, "result": self.result, "steps": self.count()}
        if self.state in ACTIVE:
            reply["now"] = self.panel.overlay.state["message"]
        elif busy:
            reply["busy"] = True            # with a task of the user's: say no more than that
        return reply

    def stop(self):
        panel = self.panel
        if self.state == "running" and panel.job is self.job:
            self.job.cancel.set()           # only this task: hands-free keeps listening
        elif self.state == "connecting":
            panel.overlay_command("stop", "")
        elif self.state == "paused":
            if panel.paused_job is self.job:
                panel.overlay_command("stop", "")
            self.state, self.result = "stopped", "Task stopped."
        return self.status()

    def go_on(self):
        panel = self.panel
        if self.state != "paused":
            raise Refused("There is no paused task of yours to continue.")
        if panel.job or panel.requesting or panel.closing or (panel.paused_job and panel.paused_job is not self.job):
            raise Refused("OpenSky is busy with something else.")
        steps = list(self.job.steps[-10:]) or ["Interrupted before progress was available."]
        self.state = "connecting"
        panel.start_job(self.task, steps)
        return self.status()

    def count(self):
        worker = getattr(self.job, "worker", self.job)
        return max(self.steps, len(getattr(worker, "lines", None) or getattr(worker, "steps", None) or ()))

    # ---- what the window reports -------------------------------------------------------
    def started(self, job):
        """Every task start. Ours is the one with the words we were given."""
        if self.state == "connecting" and job.task == self.task:
            self.state, self.result, self.job = "running", "", job
        elif self.state == "paused":
            self.state, self.result, self.job = "stopped", "The user gave OpenSky something else to do.", None

    def ended(self, job, kind, value):
        if job is self.job and self.state == "running":
            self.steps = self.count()
            self.state = kind if kind in ("finished", "failed", "paused", "stopped") else "stopped"
            self.result = str(value)[:6000] if kind != "replace" else "The user gave OpenSky something else to do."

    def refused(self, message):
        """Screen sharing was declined or did not connect."""
        if self.state == "connecting":
            self.state, self.result = "failed", message or "Screen sharing was not allowed."
