"""Exercise the background transport without a real desktop or model."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
sys.path.insert(0, str(Path(__file__).resolve().parent))
import background
import server


class ScrollTests(unittest.TestCase):
    def setUp(self):
        from test_setup import Sandbox
        self.session = Sandbox()
        self.session.remember = True
        self.addCleanup(self.session.close)
        self.session.monitor = Mock(side_effect=self.arm)
        self.events = []
        self.job = background.ScrollJob("Scroll down.", lambda *e: self.events.append(e), "scroll down")
        self.job.desktop = self.session

    def arm(self, *, ocr):
        self.assertFalse(ocr)
        self.session.parked = False
        self.session.paused.clear()

    def test_parked_grant_key_only(self):
        self.session.park()
        with patch.object(background, "command", side_effect=AssertionError("unexpected Codex")):
            self.job.run()
        self.assertEqual(self.session.events, [("NotifyKeyboardKeysym", (65366, 1)),
                                               ("NotifyKeyboardKeysym", (65366, 0))])
        self.assertIs(self.job.returned, self.session)
        self.assertTrue(self.session.parked)
        self.assertEqual(self.events[-1][0], "finished")

    def test_tab_navigation_skips_planner(self):
        self.job.action = "next tab"
        with patch.object(background, "command", side_effect=AssertionError("Unexpected planner")):
            self.job.run()
        self.assertEqual(self.events[-1][0], "finished")
        self.assertEqual([args for _, args in self.session.events],
                         [(65507,1), (65289,1), (65289,0), (65507,0)])

    def test_fast_pointer_never_clicks(self):
        from voice import navigation_command
        self.job.action = navigation_command("Move the cursor to the bottom-right corner.")
        with patch.object(background, "command", side_effect=AssertionError("Unexpected planner")):
            self.job.run()
        self.assertEqual(self.events[-1][0], "finished")
        self.assertEqual([e[0] for e in self.session.events],
                         ["NotifyPointerMotionAbsolute", "NotifyPointerMotion"] * 2)
        self.assertIsNone(navigation_command("move the pointer to the center and click"))
        self.assertIsNone(navigation_command("move the mouse to the center of the dialog"))

    def test_only_complete_shortcuts_go_direct(self):
        from voice import navigation_command
        self.assertEqual(navigation_command("Please open a new tab."), "new tab")
        self.assertEqual(navigation_command("Next tab"), "next tab")
        self.assertEqual(navigation_command("Switch windows."), "switch window")
        for text in ("Don't zoom in", "close tab", "Open a new tab and search for cats",
                     "zoom in on the picture", "press Enter", "type my password"):
            self.assertIsNone(navigation_command(text))

    def test_cancel_during_setup(self):
        self.session.monitor.side_effect = lambda **kwargs: self.job.cancel.set()
        self.job.run()
        self.assertEqual(self.events[-1][0], "stopped")
        self.assertFalse(any(name.startswith("Notify") for name, _ in self.session.events))

    def test_takeover_before_scroll(self):
        self.session.paused.set()
        self.job.run()
        self.assertEqual(self.events[-1][0], "paused")
        self.session.monitor.assert_not_called()
        self.assertEqual(self.session.events, [])

    def test_panel_still_focused(self):
        self.job.panel_focused.set()
        self.job.run()
        self.assertEqual(self.events[-1][0], "failed")
        self.assertFalse(any(name.startswith("Notify") for name, _ in self.session.events))


class Background(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.job = background.Job("--help ; echo hello", lambda *args: self.events.append(args))

    def test_stdin_result(self):
        code = """import sys,json
assert sys.stdin.read().endswith('--help ; echo hello')
print(json.dumps(dict(type='item.started',item=dict(type='mcp_tool_call',tool='desktop_status'))))
print(json.dumps(dict(type='item.completed',item=dict(type='agent_message',text='Ready'))))
print(json.dumps(dict(type='turn.completed')))
"""
        with patch.object(background,'command',return_value=[sys.executable,'-c',code]):
            self.job.run()
        self.assertEqual(self.events, [('action', ('started', 'desktop_status', {})),
                                       ('progress','Checking desktop access'), ('finished','Ready')])

    def test_interruption(self):
        for mode in ('stopped', 'paused'):
            with self.subTest(mode=mode):
                self.setUp()
                def child(path, *_):
                    code = "import time;time.sleep(20)"
                    if mode == 'paused':
                        code = f"from pathlib import Path;Path({str(path / 'interrupted')!r}).touch();" + code
                    return [sys.executable,'-c',code]
                with patch.object(background,'command',child):
                    thread=threading.Thread(target=self.job.run)
                    thread.start()
                    if mode == 'stopped':
                        time.sleep(.15)
                        self.job.cancel.set()
                    thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(self.events[-1][0],mode)

    def test_takeover_is_latched(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'control',Path(tmp)), patch.object(server,'current',Mock()) as session:
            session.expired.return_value=False
            session.paused.is_set.return_value=True
            server.watch_control()
            session.closed.set.assert_called_once()
            session.paused.is_set.return_value=False
            self.assertTrue(server.interrupted())
            with self.assertRaises(PermissionError):
                server.desktop_resume()

    def test_failure(self):
        with patch.object(background,'command',side_effect=RuntimeError("No Codex")):
            self.job.run()
        self.assertEqual(self.events,[("failed","No Codex")])


if __name__ == '__main__':
    unittest.main()
