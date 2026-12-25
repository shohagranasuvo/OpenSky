import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import agent_door
import fastdrive
from agent_door import Door, Refused


class DoorTest(unittest.TestCase):
    def setUp(self):
        self.panel = Mock(job=None, requesting=None, paused_job=None, current=None, online_request=None, closing=False)
        self.panel.task.get_visible.return_value = False
        self.panel.mode.get_selected.return_value = 0
        self.panel.overlay.state = {"message": "Clicking…"}
        self.door = Door(self.panel, None)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = patch.object(fastdrive.permissions, "root", return_value=Path(self.folder.name))
        root.start()
        self.addCleanup(root.stop)

    def begin(self, task="Type hello in the editor"):
        def start_job(text, steps=()):
            self.panel.job = Mock(spec=["task", "steps", "cancel", "lines"], task=text, steps=["a"], lines=[1, 2])
            self.panel.paused_job = None
            self.door.started(self.panel.job)
        self.panel.start_job.side_effect = start_job
        return self.door.run(task)

    def end(self, kind, value):
        job, self.panel.job = self.panel.job, None
        self.door.ended(job, kind, value)
        return job

    def test_shut_until_the_user_opens_it(self):
        for method, args in (("Run", ("Open Files",)), ("Status", ()), ("Stop", ())):
            with self.assertRaisesRegex(Refused, "AI apps"):
                self.door.handle(method, *args)
        fastdrive.save_settings(agents=True)
        self.assertEqual(self.door.handle("Status")["state"], "idle")
        with self.assertRaises(Refused):
            self.door.handle("close")

    def test_a_task_from_start_to_result(self):
        self.assertEqual(self.begin()["state"], "running")
        self.assertEqual(self.door.status()["now"], "Clicking…")
        self.end("finished", "Typed hello.")
        reply = self.door.status()
        self.assertEqual((reply["state"], reply["result"], reply["steps"]), ("finished", "Typed hello.", 2))

    def test_the_users_own_task_is_private_and_safe(self):
        mine = self.panel.job = Mock(task="Email my doctor")
        self.assertEqual(self.door.status(), {"state": "idle", "task": "", "result": "", "steps": 0, "busy": True})
        with self.assertRaisesRegex(Refused, "already working"):
            self.door.run("Open Files")
        self.door.stop()
        mine.cancel.set.assert_not_called()
        self.panel.overlay_command.assert_not_called()
        self.panel.job, self.panel.paused_job = None, mine
        with self.assertRaisesRegex(Refused, "paused a task of their own"):
            self.door.run("Open Files")

    def test_pause_continue_and_stop(self):
        self.begin()
        self.panel.paused_job = self.end("paused", "You moved the pointer.")
        self.assertEqual(self.door.status()["state"], "paused")
        self.assertEqual(self.door.go_on()["state"], "running")
        self.assertEqual(self.panel.start_job.call_args[0], ("Type hello in the editor", ["a"]))
        self.door.stop()
        self.panel.job.cancel.set.assert_called_once()
        self.end("stopped", "Task stopped.")
        self.assertEqual(self.door.status()["state"], "stopped")
        with self.assertRaises(Refused):
            self.door.go_on()

    def test_sharing_declined_and_busy_window(self):
        self.panel.start_job.side_effect = lambda *_: setattr(self.panel, "requesting", object())
        self.assertEqual(self.door.run("Type hello")["state"], "connecting")
        self.panel.requesting = None
        self.door.refused("Declined")
        self.assertEqual((self.door.state, self.door.result), ("failed", "Declined"))
        self.panel.mode.get_selected.return_value = 1
        with self.assertRaisesRegex(Refused, "Drive"):
            self.door.run("Type hello")
        for text in ("", "  \n ", "x" * 5000, "a\x00b"):
            with self.assertRaises(Refused):
                self.door.run(text)

    def test_only_the_real_server_is_trusted(self):
        self.assertFalse(agent_door.is_server(os.getpid()))
        self.assertFalse(agent_door.is_server(0))
        child = subprocess.Popen([sys.executable, "-I", str(agent_door.SERVER)], stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            end = time.monotonic() + 5
            while not agent_door.is_server(child.pid) and time.monotonic() < end:
                time.sleep(.05)
            self.assertTrue(agent_door.is_server(child.pid))
        finally:
            child.kill()
            child.communicate()


if __name__ == "__main__":
    unittest.main()
