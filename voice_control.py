"""Local spoken interruption for a single user-approved voice task."""
from contextlib import closing
import math
import threading
import time

from background import Job
from voice import check_device, command, listen, replacement


class VoiceJob(Job):
    """Only start a replacement after the original worker and microphone have exited."""
    def __init__(self, task, emit, voice, worker=Job):
        super().__init__(task, emit)
        self.voice = voice
        self.pending = ""
        self.ready = threading.Event()
        self.finished = threading.Event()
        self.worker = worker(task, self.receive)
        self.steps = self.worker.steps
        self.worker.cancel = self.cancel
        self.outcome = ("failed", "The task ended unexpectedly.")
        self.confirmed = False
        self.deadline = 0
        self.follow_until = 0

    def receive(self, kind, value):
        if kind == "action":
            if not self.pending:
                self.emit(kind, value)
            return
        if kind in ("confirm", "confirm_expired"):  # Fast Drive's questions; never swallow them
            self.emit(kind, value)
            return
        if kind == "target":  # where the next action lands, for the overlay's companion
            if not self.pending:
                self.emit(kind, value)
            return
        if kind == "progress":
            if not self.pending:
                self.emit(kind, value)
            return
        self.outcome = (kind, value)
        if kind == "finished":
            self.follow_until = time.monotonic() + 15
            if not self.pending:
                self.emit("follow", value)
        self.finished.set()

    def interrupted(self):
        if self.cancel.is_set() or self.pause.is_set():
            return True
        if self.finished.is_set():
            if self.outcome[0] == "finished" and self.follow_until:
                if not self.pending and time.monotonic() >= self.follow_until:
                    return True
            elif not self.pending or self.outcome[0] != "paused":
                return True
        return bool(self.deadline and time.monotonic() >= self.deadline)

    def handle(self, text, score):
        if self.interrupted():
            return
        action = command(text)
        if action == "stop":
            self.cancel.set()
            return
        if action == "pause" or (action == "cancel" and self.pending):
            self.worker.pause.set()
            self.pause.set()
            return
        if not math.isfinite(score) or score < .55:
            return
        if action == "cancel":
            self.cancel.set()
            return
        if action == "confirm":
            if self.ready.is_set() and self.pending and self.finished.is_set():
                self.confirmed = True
            return
        new = replacement(text, self.task)
        if new and new != self.pending:
            self.pending = new
            self.worker.pause.set()
            self.ready.clear()
            self.emit("switching", new)

    def monitor(self):
        decoder = self.voice.decoder
        decoder.cancelled = self.interrupted
        # Check protective controls as speech arrives. Only full speech can start a switch.
        decoder.reset()
        device = self.voice.device
        index = check_device(device)
        check_at = 0
        with closing(listen(device, self.interrupted)) as blocks:
            for block in blocks:
                if self.interrupted() or self.confirmed:
                    return
                now = time.monotonic()
                if now >= check_at:
                    if not self.voice.session.unlocked() or check_device(device) != index:
                        self.pause.set()
                        return
                    check_at = now + 1
                if self.pending and self.finished.is_set() and not self.ready.is_set():
                    decoder.reset()
                    self.deadline = now + 20
                    self.ready.set()
                    self.emit("switch", self.pending)
                result = decoder.feed(block)
                if result:
                    self.handle(*result)
                    if self.confirmed or self.interrupted():
                        return
                    decoder.reset()

    def run(self):
        thread = threading.Thread(target=self.worker.run, name="opensky-desktop")
        thread.start()
        error = ""
        try:
            self.monitor()
        except Exception as exc:
            error = str(exc)
            self.pause.set()
        finally:
            if not self.finished.is_set():
                self.worker.pause.set()
            thread.join()
        kind, value = self.outcome
        if self.cancel.is_set():
            kind, value = "stopped", "Task stopped."
        elif self.confirmed and not self.pause.is_set() and kind in ("paused", "finished"):
            kind, value = "replace", self.pending
        elif kind == "paused":
            if error:
                value = "Voice control paused. " + error
            elif self.pending:
                value = "Switch cancelled or expired. The original task is paused."
        self.voice.decoder.cancelled = self.voice.interrupted
        self.emit(kind, value)
