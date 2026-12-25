"""No live portal, real tokens or physical input devices are used."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import permissions
from access import forward
from background import Job
from portal import Session, Paused
from test_setup import Sandbox
import server


class PermissionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        state = patch.dict(os.environ, XDG_STATE_HOME=folder.name)
        state.start()
        self.addCleanup(state.stop)

    def test_auto_listen_is_private_and_optional(self):
        self.assertFalse(permissions.auto_listen())
        permissions.set_auto_listen(True)
        self.assertTrue(permissions.auto_listen())
        self.assertEqual((permissions.root() / "listen-on-open").stat().st_mode & 0o777, 0o600)
        permissions.set_auto_listen(False)
        self.assertFalse(permissions.auto_listen())

    def test_rotation_and_scope(self):
        self.assertTrue(permissions.save_token("previous"))
        token = permissions.root() / "drive-monitor.token"
        self.assertEqual(token.stat().st_mode & 0o777, 0o600)
        self.assertEqual(token.parent.stat().st_mode & 0o777, 0o700)
        calls = []
        with patch("portal.session_bus", return_value=Mock()):
            session = Session()
        session.remember = True
        session.unlocked = lambda: True
        def request(interface, method, *args, **options):
            calls.append((method, options))
            if method == "CreateSession":
                return dict(session_handle="/fake/grant")
            if method == "Start":
                return dict(devices=3, streams=[(1, {"size":(1024,768)})], restore_token="next")
            return {}
        session.request = request
        reply, fds = Mock(), Mock()
        reply.unpack.return_value = (0,)
        fds.get.return_value = None
        session.bus.call_with_unix_fd_list_sync.return_value = reply, fds
        with patch("portal.Capture") as capture:
            capture.return_value.sample.return_value = None, (1024,768)
            session.start()
            session.close()
        options = dict(calls)
        self.assertEqual(options["SelectDevices"]["persist_mode"].unpack(), 2)
        self.assertEqual(options["SelectDevices"]["restore_token"].unpack(), "previous")
        self.assertNotIn("restore_token", options["SelectSources"])
        self.assertEqual(permissions.take_token(), "next")
        self.assertIsNone(permissions.take_token())

    def test_decline_never_retries(self):
        permissions.save_token("old")
        with patch("portal.session_bus", return_value=Mock()):
            session = Session()
        session.remember = True
        session.unlocked = lambda: True
        session.request = Mock(side_effect=[{"session_handle":"/test"}, {}, {}, PermissionError("Declined")])
        with self.assertRaises(PermissionError):
            session.start()
        self.assertEqual(session.request.call_count, 4)
        self.assertIsNone(permissions.take_token())

    def test_forget_and_private_storage(self):
        home = permissions.engine_home()
        file = home / ".freefall/client-consent.json"
        file.parent.mkdir()
        file.write_text("test")
        self.assertEqual(permissions.engine_home(), home)
        permissions.save_token("fake")
        permissions.forget()
        self.assertFalse(file.exists())
        self.assertIsNone(permissions.take_token())
        self.assertFalse(permissions.save_token("invalid token"))
        self.assertFalse(permissions.save_token(None))

    def test_two_tasks_one_grant_and_no_stale_view(self):
        session = Sandbox()
        self.addCleanup(session.close)
        session.remember = True
        fifo = permissions.root().parent/"fake-activity"
        os.mkfifo(fifo)
        with patch("interrupt.physical_devices",return_value=[fifo]):
            for _ in range(2):
                job = Job("test", Mock())
                job.desktop = session
                def execute(tmp):
                    path = tmp/"desktop.sock"
                    self.assertIsNone(session.view)
                    with self.assertRaises(PermissionError):
                        forward(path,"desktop_key",["F5"],{})
                    forward(path,"desktop_screenshot",[],{})
                    forward(path,"desktop_key",["F5"],{})
                    job.result, job.completed = "done", True
                job.execute = execute
                job.run()
                self.assertIs(job.returned, session, job.error)
                self.assertTrue(session.parked)
                self.assertIsNone(session.guard)
                self.assertIsNone(session.observer)
                self.assertIsNone(session.view)
                self.assertIsNone(server.current)
                with self.assertRaises(Paused):
                    session.input_ready()
            self.assertEqual(len(session.events), 4)
            job = Job("stop", Mock())
            job.desktop = session
            job.cancel.set()
            job.run()
            self.assertTrue(session.closed.is_set())
            self.assertIsNone(job.returned)


if __name__ == "__main__":
    unittest.main()
