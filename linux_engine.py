"""Optional Freefall Linux backend. Each task owns a separate loopback planner."""
import json
import os
from pathlib import Path
import pty
import re
import secrets
import select
import signal
import socket
import subprocess
import tempfile
import threading
import time

from background import Job
from permissions import engine_home

ENGINE = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share") / "opensky-engines/freefall-v0.3.1/AppRun"
MODES = ("drive", "guide", "dry-run", "background", "demo")
PROVIDERS = ("chatgpt", "openai", "anthropic", "gemini", "openrouter", "ollama",
             "lmstudio", "vllm", "openai-compatible", "deepseek")
QUESTION = "Press Enter to accept, or type n and Enter to stop:"


def validate(mode, provider, target):
    if mode not in MODES[1:]:
        raise ValueError("Unknown Linux mode.")
    if mode == "demo":
        return "fake:demo", ""
    vendor, sep, name = provider.partition(":")
    if vendor not in PROVIDERS or not sep or (not name and vendor != "chatgpt") or not re.fullmatch(r"[A-Za-z0-9._:/@+-]{0,160}", name):
        raise ValueError("Choose a provider and enter a model name, for example ollama:gemma3.")
    if mode == "background" and not target:
        raise ValueError("Background requires a running app name or pid:1234.")
    if target and (not target.isprintable() or len(target) > 128 or target.startswith("-")):
        raise ValueError("Enter a valid application name.")
    return provider, target


def shutdown(proc):
    if proc is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=2)
    except ProcessLookupError:
        proc.wait()
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


class LinuxJob(Job):
    def __init__(self, task, emit, mode, provider, target):
        super().__init__(task, emit)
        self.mode = mode
        self.provider, self.target = validate(mode, provider, target)
        self.accepted = threading.Event()
        self.runs = None
        self.offset = 0
        self.trace = []
        self.summary = ""

    def update_trace(self):
        """Display only short command descriptions, never the planner context."""
        if not self.runs:
            return
        record = next(self.runs.glob("*.jsonl"), None)
        if record is None:
            return
        with record.open("rb") as stream:
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                self.offset += len(line)
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if item.get("type") == "run_done":
                    self.summary = str(item.get("summary") or "")[:1000]
                if item.get("type") != "timing":
                    continue
                command = str(item.get("command") or "").strip()
                verb = command.partition(" ")[0].lower()
                if not verb or verb in ("say", "done"):
                    continue
                if verb in ("type", "paste", "insert"):
                    command = "Enter text (hidden)"
                note = f"{item['t']:.1f}s  ·  {command[:140]}"
                self.trace.append(note)
                self.progress(note)

    def run(self):
        try:
            with tempfile.TemporaryDirectory(prefix="opensky-linux-") as tmp:
                self.launch(tmp)
        except Exception as exc:
            self.error = str(exc)
        if self.cancel.is_set():
            self.emit("stopped", "Task stopped.")
        elif self.error:
            self.emit("failed", self.error)
        else:
            self.emit("finished", self.result or "The client exited without a reply. Check the target app.")

    def launch(self, tmp):
        if not ENGINE.is_file():
            raise RuntimeError("Install the optional Linux modes with ./install-engine.sh in your OpenSky folder.")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"ws://127.0.0.1:{port}/v1/session"
        env = dict(os.environ, FREEFALL_OWNER_TOKEN=secrets.token_hex(32), FREEFALL_OWNER_BRAIN=url,
                   PYTHONUNBUFFERED="1")
        self.runs = Path(tmp) / "runs"
        brain = client = None
        self.progress("Starting the local planner")
        with tempfile.TemporaryFile() as log:
            try:
                launcher = [ENGINE, "brain"]
                if self.context:
                    launcher = [ENGINE.parent / "python/bin/python3", "-I",
                                Path(__file__).with_name("engine_context.py"), "serve", "--host", "127.0.0.1"]
                brain = subprocess.Popen(launcher + ["--port", str(port), "--provider", self.provider,
                                          "--decider", "local", "--only-named-hosted", "--runs-dir", str(self.runs)], cwd=tmp, env=env,
                                         stdin=subprocess.PIPE, stdout=log, stderr=log, start_new_session=True)
                with brain.stdin:
                    brain.stdin.write(self.context.encode())
                deadline = time.monotonic() + 20
                while not self.cancel.wait(.06):
                    status = os.pread(log.fileno(), 32768, 0).decode(errors="replace")
                    if brain.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("Planner unavailable. Check the model name, account and provider configuration.")
                    if "brain listening on " + url in status:
                        break
                if self.cancel.is_set():
                    return
                demo = self.mode == "demo"
                args = [ENGINE, "client", "--brain", url, "--mode", "dry-run" if demo else self.mode,
                        "--seconds", "120", "--max-width", "1280"]
                if self.target:
                    args += ["--private", self.target]
                if demo:
                    args += ["--fake"]
                # Keep upstream recipient consent and source-specific restore grants.
                # Never mix them with standalone Freefall or Drive state.
                env["HOME"] = tmp if demo else str(engine_home())
                master, slave = pty.openpty()
                try:
                    client = subprocess.Popen(args + ["--text", "demo" if demo else self.task],
                                              stdin=slave, stdout=slave, stderr=slave, cwd=tmp, env=env,
                                              start_new_session=True)
                    os.close(slave)
                    slave = None
                    self.read_client(client, master)
                finally:
                    if slave is not None:
                        os.close(slave)
                    os.close(master)
            finally:
                shutdown(client)
                shutdown(brain)

    def read_client(self, proc, fd):
        buf = b""
        answers, actions, messages = [], [], []
        deadline = time.monotonic() + 300
        while not self.cancel.is_set():
            if time.monotonic() > deadline:
                raise TimeoutError("The Linux task timed out.")
            self.update_trace()
            if not select.select([fd], [], [], .1)[0]:
                if proc.poll() is not None:
                    break
                continue
            try:
                block = os.read(fd, 8192)
            except OSError:
                break
            if not block:
                break
            buf += block
            if QUESTION.encode() in buf:
                self.accepted.clear()
                self.emit("consent", buf.decode(errors="replace").split(QUESTION)[0].splitlines()[-1])
                buf = b""
                until = time.monotonic()+90
                while not self.accepted.wait(.1):
                    if self.cancel.is_set() or proc.poll() is not None:
                        return
                    if time.monotonic() > until:
                        raise TimeoutError("Sharing request expired.")
                if self.cancel.is_set():
                    return
                os.write(fd, b"y\n")
                self.progress("Access accepted. Choose a window or screen in Ubuntu.")
            while b"\n" in buf:
                row, buf = buf.split(b"\n", 1)
                line = row.decode(errors="replace").strip()
                if not line:
                    continue
                messages.append(line[:500])
                if line.startswith("say:"):
                    answers.append(line[4:].strip())
                    self.progress(answers[-1])
                elif re.match(r"^c_\d+ ok=", line) or line.startswith(("confirm ", "guide:", "point:")):
                    actions.append(line)
                    if "ok=true" not in line:
                        self.progress(line)
                elif line.startswith("hosted services:"):
                    self.progress(line)
        if self.cancel.is_set():
            return
        code = proc.wait(timeout=3)
        if code or any("ok=false" in row for row in actions):
            raise RuntimeError("\n".join(messages[-4:]) or "Linux client could not finish.")
        if any(line.startswith("stopped:") for line in messages):
            self.cancel.set()
            return
        self.update_trace()
        self.result = "\n".join(answers) or self.summary or "No reply. Check the target app."
        if self.trace:
            label = "Planned steps" if self.mode in ("dry-run", "demo") else "Activity"
            self.result += "\n\n" + label + "\n" + "\n".join(self.trace[-50:])
