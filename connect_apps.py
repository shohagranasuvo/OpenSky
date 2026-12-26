"""Connect AI apps to OpenSky (MCP), without typing their configuration.

    OpenSky --connect            choose from the AI apps on this computer
    OpenSky --connect claude     one app
    OpenSky --disconnect claude
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
LAUNCHER = str(ROOT / "OpenSky")
NAME = "opensky"
RULES = ("Connected apps can give OpenSky tasks, and OpenSky does them on your desktop without asking before a step.\n"
         "Connect only apps you trust. Move the mouse to pause a task, press Ctrl+Alt+X to stop it.")


class ConnectError(RuntimeError):
    pass


def config_home():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def program(name):
    return shutil.which(name) or next((str(p) for p in (Path.home() / ".local/bin" / name, Path.home() / f".{name}/bin" / name)
                                       if os.access(p, os.X_OK)), "")


def run(*command):
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        raise ConnectError(f"{Path(command[0]).name} did not answer.") from error
    if done.returncode:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise ConnectError(lines[-1][:200] if lines else f"{Path(command[0]).name} refused.")


def read(path):
    try:
        found = json.loads(path.read_text() or "{}")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise ConnectError(f"{path} has comments or a mistake in it, so OpenSky did not change it. "
                           "Add the line under “Another app” by hand.") from error
    if not isinstance(found, dict):
        raise ConnectError(f"{path} is not a settings file OpenSky understands.")
    return found


def write(path, value):
    """Replace a settings file in one step, keeping its permissions and a copy of what was there."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = 0o600
    if path.exists():
        mode = path.stat().st_mode & 0o777
        shutil.copy2(path, path.with_name(path.name + ".before-opensky"))
    handle, part = tempfile.mkstemp(dir=path.parent, prefix=".opensky-")
    try:
        with os.fdopen(handle, "w") as out:
            json.dump(value, out, indent=2, ensure_ascii=False)
            out.write("\n")
        os.chmod(part, mode)
        os.replace(part, path)
    except OSError as error:
        Path(part).unlink(missing_ok=True)
        raise ConnectError(f"Could not save {path}.") from error


class App:
    """An app whose settings are a JSON file: {section: {name: {command, args}}}."""
    def __init__(self, key, title, file, section="mcpServers", extra=None, programs=(), folder=None):
        self.key, self.title, self._file, self.section = key, title, file, section
        self.extra, self.programs, self.folder = extra or {}, programs, folder

    @property
    def file(self):
        return self._file()

    def present(self):
        return any(program(p) for p in self.programs) or bool(self.folder and self.folder().is_dir())

    def connected(self):
        try:
            return LAUNCHER in json.dumps(read(self.file).get(self.section, {}).get(NAME, {}), ensure_ascii=False)
        except (ConnectError, AttributeError):
            return False

    def connect(self):
        settings = read(self.file)
        servers = settings.setdefault(self.section, {})
        if not isinstance(servers, dict):
            raise ConnectError(f"{self.file} is not a settings file OpenSky understands.")
        servers[NAME] = {**self.extra, "command": LAUNCHER, "args": ["--mcp-app"]}
        write(self.file, settings)

    def disconnect(self):
        settings = read(self.file)
        if isinstance(settings.get(self.section), dict) and settings[self.section].pop(NAME, None) is not None:
            write(self.file, settings)


class Command(App):
    """An app with its own command to add a server; its file is only read to see the state."""
    def __init__(self, key, title, file, add, remove, section="mcpServers"):
        super().__init__(key, title, file, section, programs=(key,))
        self.add, self.remove = add, remove

    def connected(self):
        try:
            words = self.file.read_text()
        except OSError:
            return False
        return LAUNCHER in words and "--mcp-app" in words

    def connect(self):
        if self.connected():
            return
        run(program(self.key), *self.add, NAME, "--", LAUNCHER, "--mcp-app")

    def disconnect(self):
        if self.remove:
            run(program(self.key), *self.remove, NAME)
        else:
            super().disconnect()


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def opencode_file():
    folder = config_home() / "opencode"
    return next((folder / n for n in ("opencode.jsonc", "opencode.json") if (folder / n).is_file()), folder / "opencode.jsonc")


APPS = (
    Command("claude", "Claude Code", lambda: Path.home() / ".claude.json",
            ("mcp", "add", "--scope", "user"), ("mcp", "remove", "--scope", "user")),
    Command("codex", "Codex", lambda: codex_home() / "config.toml", ("mcp", "add"), ("mcp", "remove")),
    App("claude-desktop", "Claude Desktop", lambda: config_home() / "Claude/claude_desktop_config.json",
        programs=("claude-desktop",), folder=lambda: config_home() / "Claude"),
    App("vscode", "Visual Studio Code", lambda: config_home() / "Code/User/mcp.json", section="servers",
        extra={"type": "stdio"}, programs=("code",), folder=lambda: config_home() / "Code/User"),
    App("cursor", "Cursor", lambda: Path.home() / ".cursor/mcp.json", programs=("cursor",)),
    App("gemini", "Gemini CLI", lambda: Path.home() / ".gemini/settings.json", programs=("gemini",)),
    Command("opencode", "OpenCode", opencode_file, ("mcp", "add"), (), section="mcp"),
)
OTHER = {"mcpServers": {NAME: {"command": LAUNCHER, "args": ["--mcp-app"]}}}


def allow():
    import fastdrive
    fastdrive.save_settings(agents=True)


def main(args):
    if args[0] == "--if-connected":           # uninstall.sh: quietly, and only what is ours
        app = next((app for app in APPS if app.key == args[1]), None)
        if app and app.connected():
            app.disconnect()
            print(f"{app.title}: disconnected.")
        return
    leaving = args[0] == "--disconnect"
    here = [app for app in APPS if app.present()]
    if len(args) > 1:
        chosen = [app for app in APPS if app.key in args[1:]]
        if len(chosen) != len(set(args[1:])):
            sys.exit("Choose from: " + ", ".join(app.key for app in APPS))
    else:
        if not here:
            sys.exit("No AI app found on this computer. For any other app that speaks MCP, add:\n" + json.dumps(OTHER, indent=2))
        print("AI apps on this computer:\n")
        for n, app in enumerate(here, 1):
            print(f"  {n}. {app.title}" + ("  (connected)" if app.connected() else ""))
        if not leaving:
            print("\n" + RULES)
        try:
            answer = input("\nNumbers to " + ("disconnect" if leaving else "connect") + ", or Enter for none: ")
        except (EOFError, KeyboardInterrupt):
            return
        chosen = [here[int(n) - 1] for n in re.findall(r"\d+", answer) if 0 < int(n) <= len(here)]
    bad = 0
    for app in chosen:
        try:
            if not app.present():
                raise ConnectError("not found on this computer.")
            app.disconnect() if leaving else app.connect()
            print(f"✓ {app.title}: " + ("disconnected." if leaving else "connected. Restart it, then ask it to use opensky."))
        except ConnectError as error:
            bad += 1
            print(f"✗ {app.title}: {error}")
    if chosen and not leaving and bad < len(chosen):
        allow()
    sys.exit(bool(bad))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main(sys.argv[1:])
