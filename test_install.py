"""Launcher, icon and AI app connections, in throwaway home folders."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import connect_apps
import desktop_entry


class Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        env = patch.dict(os.environ, {"HOME": folder.name, "PATH": "/usr/bin:/bin"})
        env.start()
        self.addCleanup(env.stop)
        for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "CODEX_HOME"):
            os.environ.pop(name, None)


class Launcher(Home):
    def test_install_twice_and_remove(self):
        icons = self.home / ".local/share/icons/hicolor"
        icons.mkdir(parents=True)
        (icons / "icon-theme.cache").write_text("old index")
        os.utime(icons, (1, 1))
        desktop_entry.install()
        desktop_entry.install()
        entry = (self.home / ".local/share/applications/opensky.desktop").read_text()
        self.assertIn("StartupWMClass=org.opensky.Voice", entry)      # ties the dock to the window
        self.assertTrue((icons / "scalable/apps/org.opensky.Voice.svg").is_file())
        self.assertGreater(icons.stat().st_mtime, 1)
        self.assertEqual(os.readlink(self.home / ".local/bin/opensky"), str(desktop_entry.ROOT / "OpenSky"))
        desktop_entry.remove()
        left = [f for f in self.home.rglob("*") if "opensky" in f.name.lower()]
        self.assertEqual(left, [])

    def test_never_replaces_another_program(self):
        other = self.home / ".local/bin/opensky"
        other.parent.mkdir(parents=True)
        other.write_text("someone else's")
        with self.assertRaises(SystemExit):
            desktop_entry.install()
        desktop_entry.remove()
        self.assertEqual(other.read_text(), "someone else's")

    def test_the_window_uses_the_same_name(self):
        window = Path(desktop_entry.ROOT / "voice_window.py").read_text()
        self.assertIn(f'application_id="{desktop_entry.APP_ID}"', window)


class Connect(Home):
    def app(self, key):
        return next(a for a in connect_apps.APPS if a.key == key)

    def test_settings_files_keep_everything_else(self):
        for key, name, section in (("claude-desktop", ".config/Claude/claude_desktop_config.json", "mcpServers"),
                                   ("vscode", ".config/Code/User/mcp.json", "servers"),
                                   ("cursor", ".cursor/mcp.json", "mcpServers"), ("gemini", ".gemini/settings.json", "mcpServers")):
            app, file = self.app(key), self.home / name
            before = {"theme": "নীল", section: {"other": {"command": "x"}}}
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps(before))
            file.chmod(0o640)
            self.assertFalse(app.connected())
            app.connect()
            app.connect()
            now = json.loads(file.read_text())
            self.assertTrue(app.connected(), key)
            self.assertEqual(now[section]["opensky"]["args"], ["--mcp-app"])
            self.assertEqual((now["theme"], now[section]["other"]), ("নীল", {"command": "x"}))
            self.assertEqual(file.stat().st_mode & 0o777, 0o640)
            app.disconnect()
            self.assertEqual(json.loads(file.read_text()), before)

    def test_a_new_settings_file(self):
        self.app("cursor").connect()
        self.assertTrue(self.app("cursor").connected())

    def test_a_file_with_comments_is_left_alone(self):
        file = self.home / ".cursor/mcp.json"
        file.parent.mkdir()
        for words in ('{ // mine\n "mcpServers": {} }', "[]", '{"mcpServers": []}'):
            file.write_text(words)
            with self.assertRaises(connect_apps.ConnectError):
                self.app("cursor").connect()
            self.assertEqual(file.read_text(), words)

    def test_an_app_with_its_own_command(self):
        fake = self.home / ".local/bin/claude"
        fake.parent.mkdir(parents=True)
        fake.write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\n[ "$2" = add ] && echo "$*" > "$HOME/.claude.json" || echo > "$HOME/.claude.json"\n')
        fake.chmod(0o755)
        os.environ["PATH"] = f"{fake.parent}:/usr/bin:/bin"
        app = self.app("claude")
        self.assertTrue(app.present())
        app.connect()
        self.assertTrue(app.connected())
        app.connect()                                    # already there: not added twice
        app.disconnect()
        self.assertFalse(app.connected())
        self.assertEqual((self.home / "calls").read_text().splitlines(),
                         [f"mcp add --scope user opensky -- {connect_apps.LAUNCHER} --mcp-app", "mcp remove --scope user opensky"])
        fake.write_text("#!/bin/sh\necho Too old >&2\nexit 2\n")
        with self.assertRaisesRegex(connect_apps.ConnectError, "Too old"):
            app.connect()


if __name__ == "__main__":
    unittest.main()
