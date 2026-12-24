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
        self.assertEqual(self.events, [('progress','Checking desktop access'), ('finished','Ready')])

    def test_interruption(self):
        for mode in ('stopped', 'paused'):
            with self.subTest(mode=mode):
                self.setUp()
                def child(path):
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
