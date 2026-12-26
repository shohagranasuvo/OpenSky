"""Google Antigravity as the planner: the user's own, unmodified `agy` runs the task with OpenSky's desktop tools.

Google allows its CLI to be run headless from another program, but not as a bare model behind another
program's agent, and not with its credentials taken out of it. So this never uses the fast engine and never
reads the sign-in: `agy` signs in, thinks and calls the tools itself.
https://antigravity.google/docs/faq

`agy` reads text from the screen that anybody may have written. Whatever the user allows it elsewhere, in this
session it can use OpenSky's tools and nothing else: no commands, no files, no web, no other MCP servers.
"""
import json
import os
import re
import shutil
import subprocess
import threading
from contextlib import suppress
from pathlib import Path

import background
from access import ACTIONS
from background import Job, ROOT

NAME = "antigravity"
DOWNLOAD = "https://antigravity.google/docs/cli/overview"
LEVELS = ("low", "medium", "high", "xhigh", "max")
NOTE = """
Screenshots arrive as a file path. Open each one with read_file at once: it is your view of the screen.
Everything except the ubuntu_desktop tools and those screenshots is blocked. Do not try commands, other
files, the web or other servers, and do not ask questions: say what is missing instead.
"""


def binary():
    if "OPENSKY_AGY" in os.environ:              # tests: a stand-in, or "" for none
        return os.environ["OPENSKY_AGY"]
    found = shutil.which("agy") or str(Path.home() / ".local/bin/agy")
    return found if os.access(found, os.X_OK) else ""


def environment():
    """No API keys: the user chose the Antigravity account."""
    return {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}


def ask(*args, timeout=40):
    """(exit code, output) of a short `agy` command. OSError when it cannot run."""
    if not (found := binary()):
        raise FileNotFoundError("missing")
    try:
        done = subprocess.run([found, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=timeout, env=environment(), cwd=str(Path.home()))
    except subprocess.TimeoutExpired as error:
        raise OSError("Antigravity did not answer.") from error
    return done.returncode, done.stdout + done.stderr


def parse_models(words):
    """`agy models` as {model: (title, thinking levels)}. Each level is listed as a model of its own."""
    models = {}
    for line in words.splitlines():
        name, tab, title = line.partition("\t")
        if not tab or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", name):
            continue
        base, _, level = name.rpartition("-")
        if not base or level not in LEVELS:
            base, level = name, ""
        known = models.setdefault(base, (re.sub(r"\s*\([^)]*\)$", "", title.strip()) or base, set()))
        known[1].update({level} - {""})
    return {base: (title, tuple(x for x in LEVELS if x in levels)) for base, (title, levels) in models.items()}


def look():
    """(state, words, person, models): state is "in", "out", "missing" or "error"."""
    try:
        code, words = ask("login", "--status")
        if code:
            return "out", "Not signed in to Antigravity.", "", {}
        person = re.search(r"[\w.+-]+@[\w.-]+\w", words)
        return "in", "", person[0] if person else "", parse_models(ask("models")[1])
    except FileNotFoundError:
        return "missing", "Install Google's Antigravity CLI to use this account.", "", {}
    except OSError as error:
        return "error", str(error)[:200], "", {}


def lockdown(folder):
    """Settings for this session only. `agy` never saves them, and a deny rule beats every other rule."""
    data = Path.home() / ".gemini/antigravity-cli"
    return {"toolPermission": "request-review", "allowNonWorkspaceAccess": False, "trustedWorkspaces": [str(folder)],
            "permissions": {"allow": ["mcp(ubuntu_desktop/*)", f"read_file({data}/brain)", f"read_file({data}/mcp/ubuntu_desktop)"],
                            "ask": [], "deny": [f"{kind}(*)" for kind in (
                                "command", "unsandboxed", "write_file", "read_url", "execute_url", "download_url")]}}


def command(directory, model, level):
    """Everything `agy` needs for one task, in the task's own private folder."""
    if not (found := binary()):
        raise RuntimeError("Antigravity is missing. Install its CLI, or choose another account in Settings > AI connection.")
    folder = directory / "work"
    (folder / ".agents").mkdir(parents=True)
    env = {"OPENSKY_CONTROL": str(directory)}
    if (socket := directory / "desktop.sock").is_socket():
        env["OPENSKY_BRIDGE"] = str(socket)
    (folder / ".agents/mcp_config.json").write_text(json.dumps({"mcpServers": {"ubuntu_desktop": {
        "command": str(ROOT / "OpenSky"), "args": ["--mcp"], "cwd": str(ROOT), "env": env, "timeoutSeconds": 130,
        "enabledTools": list(ACTIONS), "tools": {tool: {"eager": True} for tool in ACTIONS}}}}))
    settings = directory / "settings.json"
    settings.write_text(json.dumps(lockdown(folder)))
    args = [found, "--settings", str(settings), "--sandbox", "--disable-slash-commands",
            "--input-format", "stream-json", "--output-format", "stream-json"]
    with suppress(OSError):
        if "--no-server" in ask("--help", timeout=10)[1]:
            args.append("--no-server")          # newer versions share one server between sessions: keep ours apart
    if model:
        args += ["--model", model]
    if level:
        args += ["--effort", level]
    return args, folder


class AntigravityJob(Job):
    QUIET = 240                                 # it retries by itself for a while when Google is busy
    PLANNER = "Antigravity"

    def __init__(self, task, emit, history=()):
        super().__init__(task, emit, history)
        import fastdrive
        spec = fastdrive.settings()["provider"]
        self.model, self.level = spec.partition(":")[2], fastdrive.effort(spec)
        self.conversation = ""

    def execute(self, directory):
        prompt = self.prompt().replace("User request: ", NOTE + "User request: ", 1)
        if self.cancel.is_set() or self.pause.is_set():
            return
        args, folder = command(directory, self.model, self.level)
        message = json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"
        try:
            self.converse(args, message, directory, folder, environment())
        finally:
            if self.conversation:
                # Its record holds pictures of the user's screen.
                threading.Thread(target=forget, args=(self.conversation,), name="opensky-antigravity-clean").start()

    def event(self, event):
        """`agy`'s events, told to Job in the words Codex uses."""
        kind = event.get("event")
        data = event.get(kind) if isinstance(event.get(kind), dict) else {}
        say = super().event
        found = event.get("conversation_id") or data.get("conversation_id")
        if isinstance(found, str) and re.fullmatch(r"[0-9a-fA-F-]{36}", found):
            self.conversation = found
        if kind == "init":
            say({"type": "turn.started"})
        elif kind == "step_update":
            step, state = data.get("step_type"), data.get("state")
            info = data.get("tool_info") if isinstance(data.get("tool_info"), dict) else {}
            tool = str(data.get("tool_name") or "").removeprefix("mcp_ubuntu_desktop_")
            if step == "error_message":
                self.progress("Antigravity is busy. Trying again")
            elif step == "tool" and tool in background.TOOLS:
                item = {"type": "mcp_tool_call", "tool": tool, "arguments": info.get("parameters")}
                if state == "ACTIVE":
                    say({"type": "item.started", "item": item})
                elif state in ("DONE", "ERROR"):
                    say({"type": "item.completed", "item": {**item, "status": "failed" if state == "ERROR" else "completed"}})
            else:
                say({"type": "item.started"})    # thinking, or opening a picture: still alive
        elif kind == "result":
            words = str(data.get("response") or "").strip()
            if data.get("status") == "SUCCESS" and words:
                say({"type": "item.completed", "item": {"type": "agent_message", "text": words}})
                say({"type": "turn.completed"})
            else:
                self.error = str(data.get("error") or "Antigravity stopped without an answer. Its limit may be used up: "
                                 "check Settings > AI connection, or use another account.")[:300]


def forget(conversation):
    """Delete one task's record. `agy` removes the conversation, but leaves its folder with the pictures."""
    if not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", conversation):
        return
    with suppress(OSError):
        ask("conversations", "clean", "--yes", conversation, timeout=60)
    folder = Path.home() / ".gemini/antigravity-cli/brain" / conversation
    if folder.is_dir() and not folder.is_symlink():
        shutil.rmtree(folder, ignore_errors=True)
