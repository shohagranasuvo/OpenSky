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

    def test_plan_and_verified_input(self):
        from vision import Observer
        self.desktop.observer = Observer(self.desktop.capture, self.desktop.native, self.desktop.closed)
        self.desktop.observer.start()
        with tempfile.TemporaryDirectory() as tmp, bridge(Path(tmp), self.desktop, self.job):
            sock = Path(tmp) / "desktop.sock"
            plan = ["Find the field", "Focus it", "Verify the result"]
            forward(sock, "desktop_observe", [], {"plan": plan})
            self.assertEqual(self.job.plan, tuple(plan))
            forward(sock, "desktop_key", ["Tab"], {})
            self.assertTrue(self.job.unverified)
            forward(sock, "desktop_observe", [], {"include_image": False})
            self.assertTrue(self.job.unverified)
            forward(sock, "desktop_screenshot", [], {})
            self.assertFalse(self.job.unverified)
            self.job.panel_focused.set()
            with self.assertRaisesRegex(PermissionError, "OpenSky has focus"):
                forward(sock, "desktop_type", ["blocked"], {})
            self.assertEqual(len(self.desktop.events), 2)
            self.assertTrue(self.job.input_failed)

    def test_no_success_without_visual_follow_up(self):
        job = self.job
        job.completed, job.result, job.unverified = True, "done", True
        job.execute = Mock()
        job.run()
        self.assertEqual(job.emit.call_args.args[0], "failed")

    def test_block_sensitive_click_before_input(self):
        from vision import Line
        self.desktop.observer = Mock(lines=(Line("Send", (3000, 3000, 6000, 6000)),))
        with tempfile.TemporaryDirectory() as tmp, bridge(Path(tmp), self.desktop, self.job):
            sock = Path(tmp) / "desktop.sock"
            self.desktop.screenshot()
            for action in ("left", "click"):
                self.job.pause.clear()
                with self.assertRaisesRegex(PermissionError, "sensitive action"):
                    forward(sock, "desktop_pointer", [], {"x": 700, "y": 470, "action": action})
            self.assertTrue(self.job.pause.is_set())
            self.assertFalse(self.desktop.events)

    def test_one_time_approval_allows_exactly_one_sensitive_action(self):
        from vision import Line
        self.desktop.observer = Mock(lines=(Line("Send", (3000, 3000, 6000, 6000)),))
        self.job.approved, self.job.approved_action = 1, "Click “Send”"
        with tempfile.TemporaryDirectory() as tmp, bridge(Path(tmp), self.desktop, self.job):
            sock = Path(tmp) / "desktop.sock"
            self.desktop.screenshot()
            forward(sock, "desktop_pointer", [], {"x": 700, "y": 470, "action": "left"})
            self.assertEqual(self.job.approved, 0)
            self.assertTrue(self.desktop.events)  # the approved click was sent
            self.desktop.screenshot()
            with self.assertRaisesRegex(PermissionError, "sensitive action"):
                forward(sock, "desktop_pointer", [], {"x": 700, "y": 470, "action": "left"})
            self.assertEqual(self.job.review_action, "Click “Send”")
            self.assertTrue(self.job.pause.is_set())

    def test_review_reason_describes_the_action(self):
        from access import review_reason
        from vision import Line
        self.desktop.screenshot()
        self.desktop.observer = Mock(lines=(Line("Delete", (3000, 3000, 6000, 6000)),))
        self.assertEqual(review_reason(self.desktop, "tidy up", "desktop_pointer", [700, 470, "left"], {}),
                         "Click “Delete”")
        self.assertEqual(review_reason(self.desktop, "delete the draft", "desktop_key", ["Delete"], {}),
                         "Press Delete")
        self.assertEqual(review_reason(self.desktop, "write hello", "desktop_key", ["a"], {}), "")

    def test_explicit_send(self):
        from access import review_required
        from vision import Line
        self.desktop.screenshot()
        def blocked(task, label):
            self.desktop.observer = Mock(lines=(Line(label, (3000, 3000, 6000, 6000)),))
            return review_required(self.desktop, task, "desktop_pointer", [700, 470, "left"], {})
        task = "Please send Maya a message saying hello"
        self.assertFalse(blocked(task, "Send"))
        self.assertFalse(review_required(self.desktop, task, "desktop_key", ["Enter"], {}))
        self.assertFalse(blocked("Submit this form", "Submit"))
        for label in ("Buy", "Delete", "Submit", "Send money"):
            self.assertTrue(blocked(task, label))
        for request in ("Send money to Maya", "Draft a message", "Don't send", "Type 'send hello'", "Send nothing, wait"):
            self.assertTrue(blocked(request, "Send"))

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
