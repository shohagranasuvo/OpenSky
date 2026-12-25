"""Continuous Drive voice input. Only the GTK thread dispatches desktop work."""
import asyncio
from contextlib import closing
import json
import math
import queue
import re
import threading
import time
from types import SimpleNamespace

from online_voice import LIMIT, SpeechConnection, SpeechGate, transcribe
from voice import MODEL, RATE, SpeechDetector, check_device, command, listen

MAX_WAIT = 90
# 32 ms frames. Retain a short lead-in for initial consonants.
END_FRAMES = 14
CORRECTION = re.compile(
    r"^(?:(?:hey )?(?:open ?)?sky[, ]+)?(?:actually|instead(?: do)?|i mean|"
    r"no[, ]+instead|change (?:the )?task to|switch task to|cancel that and|"
    r"বরং|তার বদলে)[,.! ।]+(.+)", re.I)
STOP_WORDS = ("stop listening", "stop online voice", "stop voice control", "স্টপ", "থামো", "শোনা বন্ধ করো")


def control(text):
    words = " ".join(text.lower().strip(" .!?।").split())
    if words in STOP_WORDS or command(text) in ("pause", "stop"):
        return "stop"
    if command(text) == "cancel" or words in (
            "cancel that", "cancel task", "stop task", "stop the task", "never mind",
            "cancel everything", "বাতিল করো", "বাতিল করুন"):
        return "cancel"
    if re.fullmatch(r"(?:(?:what|which) (?:ai )?model (?:are you using|do you use|is active)|"
                    r"show (?:the |your )?model(?: info| information|s)?)", words):
        return "models"
    if words in ("clear memory", "forget context", "clear context", "forget the conversation"):
        return "clear"
    if not words or not any(c.isalpha() for c in words):
        return "ignore"
    if re.fullmatch(r"(?:hello|hi|okay|thanks?|thank you(?: for watching)?|confirm|yes|no)", words):
        return "ignore"
    if re.match(r"^(?:(?:hey )?(?:open ?)?sky[, ]+)?(?:please )?(?:do not|don['’]t|never)\b", words):
        return "ignore"
    return "task"


class ContinuousVoice:
    def __init__(self, device, mode, emit, unlocked):
        self.device, self.mode, self.emit, self.unlocked = device, mode, emit, unlocked
        self.stop = threading.Event()
        self.finish = threading.Event()
        self.clips = queue.Queue(maxsize=5)
        self.source = None
        self.interrupt_at = 0
        # These fields are owned by the GTK thread.
        self.ready = False
        self.pending = []
        self.discard_before = 0
        self.browser = ""
        self.last_action = ""
        self.replacing_access = None
        self.hearing = False
        self.processing = False
        self.transcript = ""
        self.translation = ""
        self.clips_sent = 0

    def check(self):
        if not self.unlocked():
            raise RuntimeError("Desktop locked. Voice control stopped.")
        if check_device(self.device) != self.source:
            raise RuntimeError("Microphone changed. Start a new session.")

    def consume(self):
        connection = SpeechConnection(lambda name: self.emit("model", name),
                                      lambda: self.emit("uploaded", None))
        with asyncio.Runner() as loop:
            try:
                self.process_clips(loop, connection)
            finally:
                loop.run(connection.close())

    def process_clips(self, loop, connection):
        while not self.stop.is_set():
            try:
                stamp, pcm = self.clips.get(timeout=.1)
            except queue.Empty:
                if connection.proc and time.monotonic() - connection.last >= 60:
                    loop.run(connection.close())
                continue
            def cancelled():
                return self.stop.is_set() or stamp < max(self.discard_before, self.interrupt_at)
            try:
                if cancelled():
                    continue
                if time.monotonic() - stamp > MAX_WAIT:
                    self.emit("notice", "Old request skipped. Please repeat it.")
                    continue
                self.check()
                if cancelled():
                    continue
                self.emit("sending", self.mode)
                text = loop.run(transcribe(pcm, self.mode, SimpleNamespace(is_set=cancelled),
                                           commands=True, connection=connection))
                if cancelled():
                    continue
                self.check()
                if connection.transcript and control(connection.transcript) in ("ignore", "cancel", "stop"):
                    # A translation must not turn an explicit negation into a task.
                    text = connection.transcript
                if text and control(text) == "stop":
                    self.stop.set()
                    return
                if text:
                    self.emit("transcript", (stamp, connection.transcript or text, text))
                self.emit("instruction", (stamp, text))
            except (Exception, asyncio.CancelledError) as exc:
                if not cancelled():
                    self.emit("notice", str(exc) if isinstance(exc, RuntimeError)
                              else "Could not transcribe. Listening for the next request.")
            finally:
                self.emit("processed", None)
                del pcm

    def interrupt(self, stamp, redirect=False):
        # Bypass a blocked transcription. Only the UI can dispatch a new task.
        self.interrupt_at = stamp
        while True:
            try:
                self.clips.get_nowait()
            except queue.Empty:
                break
        self.emit("interrupt", (stamp, redirect))

    def capture(self):
        import vosk
        vad = SpeechDetector()
        vosk.SetLogLevel(-1)
        model = vosk.Model(str(MODEL))
        grammar = json.dumps(["stop", "stop listening", "stop voice control", "stop online voice",
                              "cancel", "cancel that", "cancel task", "stop task", "actually",
                              "instead", "change task to", "[unk]"])
        rec = None
        redirected = False
        pending, pcm = bytearray(), bytearray()
        gate = SpeechGate()
        frames = 0
        meter_at = check_at = 0
        overflow = False
        with closing(listen(self.device, self.stop.is_set)) as blocks:
            for block in blocks:
                if self.stop.is_set():
                    return
                now = time.monotonic()
                if now >= check_at:
                    self.check()
                    check_at = now + 1
                if now >= meter_at:
                    peak = max(map(abs, memoryview(block).cast("h")), default=0)
                    self.emit("level", min(1, math.sqrt(peak / 16000)))
                    meter_at = now + .12
                pending.extend(block)
                while len(pending) >= 1024 and not self.stop.is_set():
                    frame = bytes(pending[:1024])
                    del pending[:1024]
                    if not overflow:
                        pcm.extend(frame)
                    if not gate.feed(frame, vad.score(frame)):
                        # Keep just the onset and a short lead-in while idle.
                        del pcm[:-12288]
                        if self.finish.is_set():
                            self.finish.clear()
                            self.emit("notice", "No clear speech yet. Try again.")
                        continue
                    frames += 1
                    if rec is None:
                        started = now - .128
                        rec = vosk.KaldiRecognizer(model, RATE, grammar)
                        rec.AcceptWaveform(bytes(pcm))
                        self.emit("hearing", True)
                    elif rec is not None and len(pcm) <= RATE * 2 * 5:
                        rec.AcceptWaveform(frame)
                    if rec is not None and not redirected and frames % 4 == 0 and not gate.quiet:
                        partial = json.loads(rec.PartialResult()).get("partial", "")
                        if partial.split(" ", 1)[0] in ("actually", "instead"):
                            # A partial can revoke input, never authorize work.
                            self.interrupt(started, redirect=True)
                            redirected = True
                    if len(pcm) > LIMIT:
                        pcm.clear()
                        overflow = True
                    finish = self.finish.is_set()
                    if finish:
                        self.finish.clear()
                    if gate.quiet < END_FRAMES and not finish:
                        continue
                    self.emit("hearing", False)
                    local = json.loads(rec.FinalResult()).get("text", "") if len(pcm) <= RATE * 2 * 5 else ""
                    if overflow:
                        self.emit("notice", "Long speech skipped. Keep each command under 18 seconds.")
                    elif control(local) == "stop":
                        self.stop.set()
                        return
                    elif control(local) == "cancel":
                        self.interrupt(started)
                    else:
                        if not redirected and local.split(" ", 1)[0] in ("actually", "instead"):
                            self.interrupt(started, redirect=True)
                        try:
                            self.clips.put_nowait((started, bytes(pcm)))
                        except queue.Full:
                            self.emit("notice", "Speech queue full. Please repeat your last command.")
                    pcm.clear()
                    gate.reset()
                    frames = 0
                    overflow = redirected = False
                    rec = None

    def run(self):
        message = "Voice control stopped. Microphone off."
        worker = threading.Thread(target=self.consume, name="opensky-transcribe")
        try:
            self.source = check_device(self.device)
            self.check()
            worker.start()
            self.capture()
        except Exception as exc:
            message = str(exc) or "Microphone unavailable."
        finally:
            self.stop.set()
            self.emit("stopping", message)
            if worker.is_alive():
                worker.join()
            while not self.clips.empty():
                self.clips.get_nowait()
            self.emit("ended", message)
