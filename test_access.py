"""Test approved-session transfer using a private socket and fake desktop."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_setup import Sandbox
from access import bridge, forward, ACTIONS
from background import Job, command
import server
from voice_window import Panel


class Access(unittest.TestCase):
    def setUp(self):
        self.desktop = Sandbox()
        self.job = Job("check", Mock())

    def tearDown(self):
        self.desktop.close()

    def test_scoped_controls(self):
        with tempfile.TemporaryDirectory() as tmp, patch("background.shutil.which", return_value="/usr/bin/codex"):
            root = Path(tmp)
            sock = root / "desktop.sock"
            self.assertNotIn("approval_mode", str(command(root)))
            with bridge(root, self.desktop, self.job):
                config = str(command(root))
                for name in ACTIONS:
                    self.assertIn(name + ".approval_mode", config)
                for name in ("desktop_start", "desktop_resume", "desktop_stop", "stop"):
                    with self.assertRaises(PermissionError):
                        forward(sock, name, [], {})
                with self.assertRaises(PermissionError):
                    forward(sock, "desktop_key", ["F5"], {})
                image = forward(sock, "desktop_screenshot", [], {})
                self.assertEqual(image[-1].type, "image")
                forward(sock, "desktop_key", ["F5"], {})
                self.assertEqual(len(self.desktop.events), 2)
                self.desktop.paused.set()
                with self.assertRaises(PermissionError):
                    forward(sock, "desktop_key", ["F5"], {})
            self.assertIsNone(server.current)
            self.assertFalse(sock.exists())
            self.assertTrue(self.desktop.closed.is_set())

    def test_block_sensitive_click_before_input(self):
        from vision import Line
        self.desktop.observer = Mock(lines=(Line("Send", (3000, 3000, 6000, 6000)),))
        with tempfile.TemporaryDirectory() as tmp, bridge(Path(tmp), self.desktop, self.job):
            sock = Path(tmp) / "desktop.sock"
            self.desktop.screenshot()
            with self.assertRaisesRegex(PermissionError, "sensitive action"):
                forward(sock, "desktop_pointer", [], {"x": 700, "y": 470, "action": "left"})
            self.assertTrue(self.job.pause.is_set())
            self.assertFalse(self.desktop.events)

    def test_stop_during_input(self):
        from portal import Paused
        with tempfile.TemporaryDirectory() as tmp, bridge(Path(tmp), self.desktop, self.job):
            self.desktop.input_ready()
            self.job.pause.set()
            with self.assertRaises(Paused):
                self.desktop.input_ready()
        self.assertIsNone(self.desktop.active_job)

    def test_decline_keeps_request_without_running_it(self):
        panel = Mock(closing=False)
        Panel.access_ready(panel, self.desktop, ("open browser", (), None), "Declined")
        panel.start_job.assert_not_called()
        panel.entry.set_text.assert_called_once_with("open browser")
        self.assertTrue(self.desktop.closed.is_set())

    def test_access_expires(self):
        panel = Mock(grant=self.desktop)
        self.desktop.closed.set()
        self.assertFalse(Panel.check_access(panel,self.desktop))
        panel.end_access.assert_called_once()


if __name__ == "__main__":
    unittest.main()
