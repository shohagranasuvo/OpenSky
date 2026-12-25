"""Test interruption, local OCR and change observation without the user's screen."""
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tempfile
import json

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_setup import Sandbox
import server
from portal import Paused, GLib, session_bus
from interrupt import Takeover, subscribe_stop, STOP_COMMAND
from vision import Observer, recognize, changes, thumbnail
from PIL import Image, ImageFont, ImageDraw


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.s = server.current = Sandbox()
        self.s.screenshot()

    def tearDown(self):
        server.desktop_stop()

    def test_old_text_never_matches_during_transition(self):
        from vision import Line
        obs = Observer(self.s.capture, self.s.native, self.s.closed)
        obs.revision, obs.read_revision = 2, 1
        obs.last_change = time.monotonic()
        obs.lines = obs.added = (Line("Old dialog", (1,2,3,4)),)
        self.assertFalse(obs.observe(None, "Old dialog", 0)["condition_met"])
        self.assertFalse(obs.observe(None, "", 0)["lines"])
        self.assertFalse(obs.observe(None, "", 0)["new_text"])

    def test_wait_for_delayed_frame(self):
        obs = Observer(self.s.capture, self.s.native, self.s.closed)
        def paint():
            with obs.lock:
                obs.revision += 1
                obs.last_change = time.monotonic()
                obs.lock.notify_all()
        timer = threading.Timer(.20, paint)
        timer.start()
        self.assertTrue(obs.settle(0, self.s.input_ready))
        timer.join()
        self.assertGreaterEqual(time.monotonic()-obs.last_change, .14)
        self.s.paused.set()
        with self.assertRaises(Paused):
            obs.settle(1, self.s.input_ready)

    def test_planner_timeout(self):
        from background import Job
        job = Job("Inspect", lambda *args: None)
        job.last_activity -= 16
        job.watchdog()
        self.assertTrue(job.waiting)
        job.event({"type":"item.completed"})
        job.watchdog()
        self.assertFalse(job.waiting or job.pause.is_set())
        job.last_activity -= 76
        job.watchdog()
        self.assertTrue(job.stalled and job.pause.is_set())

    def test_stop_key(self):
        old = self.s.call
        def cancel(*args, **kwargs):
            old(*args, **kwargs)
            if len(self.s.events)==2:
                self.s.closed.set()
        self.s.call = cancel
        with self.assertRaises(PermissionError):
            server.desktop_key("a", ["ctrl"])
        self.assertEqual([e[1] for e in self.s.events[:-1]],
                         [(65507,1),(97,1),(97,0),(65507,0)])
        self.assertIsNone(server.current)

    def test_pause_drag(self):
        old = self.s.call
        def cancel(*args, **kwargs):
            old(*args, **kwargs)
            if len(self.s.events) == 4:
                server.desktop_pause()
        self.s.call = cancel
        with self.assertRaises(Paused):
            server.desktop_pointer(10,10,"drag",300,300)
        self.assertEqual(len(self.s.events),5)
        self.assertEqual(self.s.events[-1],("NotifyPointerButton",(272,0)))
        with self.assertRaises(Paused):
            server.desktop_type("blocked")
        self.assertIsNotNone(server.current)

    def test_poll_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            channel = Path(tmp)/"ready"
            os.mkfifo(channel)
            with patch("interrupt.physical_devices",return_value=[channel]), patch("interrupt.inform"):
                guard = Takeover(self.s.closed,self.s.paused)
                guard.arm()
                self.s.guard = guard  # typing starts the watcher, as in a real session
                self.addCleanup(setattr, self.s, "guard", None)
                started = threading.Event()
                finished = threading.Event()
                def type_letters():
                    started.set()
                    try:
                        server.desktop_type("abcdef"*50)
                    except Paused:
                        finished.set()
                t = threading.Thread(target=type_letters)
                t.start()
                started.wait(1)
                self.assertTrue(guard.live.wait(3))  # typing has sent its first key
                time.sleep(0.04)
                start = time.perf_counter()
                with channel.open('wb') as output:
                    output.write(b'x')
                t.join(1)
                elapsed = (time.perf_counter()-start)*1000
                self.assertTrue(finished.is_set())
                self.assertLess(elapsed,250)
                self.assertLess(len(self.s.events),600)
                self.assertEqual(self.s.events[-1][1][-1],0)
                guard.thread.join(1)
                print("Simulated hardware readiness to typing halt",round(elapsed,2),"ms")

    def test_observe(self):
        self.s.observer = observer = Observer(self.s.capture, self.s.native, self.s.closed)
        observer.start()
        snapshot = server.desktop_observe(timeout_s=2)
        state = json.loads(snapshot[0].text)
        self.assertTrue(state["condition_met"])
        self.assertEqual(snapshot[2].type,"image")
        update = server.desktop_observe(state["revision"],timeout_s=2,include_image=False)
        self.assertGreater(json.loads(update[0].text)["revision"],state["revision"])
        self.assertEqual(len(update),1)
        timeout = server.desktop_observe(wait_text="unseen phrase",timeout_s=0.1,include_image=False)
        self.assertFalse(json.loads(timeout[0].text)["condition_met"])

    def test_real_ocr(self):
        sample = Image.new("RGB",(1600,1000),"white")
        original = thumbnail(sample)
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",40)
        ImageDraw.Draw(sample).text((150,300),"Ubuntu live status",font=font,fill="black")
        self.assertIsNotNone(changes(original,thumbnail(sample)))
        self.assertIsNone(changes(original,original))
        lines=recognize(sample,self.s.closed)
        self.assertEqual(lines[0].text,"Ubuntu live status")
        self.assertGreater(lines[0].bounds[0],850)
        self.assertLess(lines[0].bounds[0],1100)

    def test_stop_channel_private_bus(self):
        # Use an isolated session bus so this check cannot affect another sharing session.
        code = """import sys,threading,subprocess,time
sys.path.insert(0,'.')
from portal import GLib,session_bus
from interrupt import subscribe_stop,STOP_COMMAND
bus=session_bus()
stopped=threading.Event()
sub=subscribe_stop(bus,stopped)
loop=GLib.MainLoop()
threading.Thread(target=loop.run,daemon=True).start()
start=time.perf_counter()
subprocess.run(STOP_COMMAND.split(),check=True)
assert stopped.wait(2)
print("Stop command to event",round((time.perf_counter()-start)*1000,2),"ms")
bus.signal_unsubscribe(sub)
loop.quit()
"""
        subprocess.run(["dbus-run-session","--",sys.executable,"-I","-c",code],
                        cwd=Path(__file__).parent,check=True,timeout=6)


if __name__=="__main__":
    unittest.main()
