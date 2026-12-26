"""Continuous Drive voice input. Only the GTK thread dispatches desktop work."""
import asyncio
from contextlib import closing
import math
import queue
import re
import threading
import time
from types import SimpleNamespace

import speech_models
from online_voice import HINT, LIMIT, SpeechConnection, SpeechGate, transcribe
from voice import check_device, command, listen

MAX_WAIT = 90
# 32 ms frames. Retain a short lead-in for initial consonants.
END_FRAMES = 14
EARLY_FRAMES = 5     # recognize already this far into a pause; the pause itself still decides
LIVE_FRAMES = 25     # refresh the live caption about every 0.8 s of speech
CORRECTION = re.compile(
    r"^(?:(?:hey )?(?:open ?)?sky[, ]+)?(?:actually|instead(?: do)?|i mean|"
    r"no[, ]+instead|change (?:the )?task to|switch task to|cancel that and|"
    r"বরং|তার বদলে)[,.! ।]+(.+)", re.I)
HOLD = 3.0           # how long an unfinished sentence waits for its other half
WAKE = r"^(?:(?:hey )?(?:open ?)?sky[, ]+)?(?:(?:please|can you|could you|now) )*"
# "Open…", "Go to my…": nothing can be done with these alone.
BARE = re.compile(WAKE + r"(?:open|launch|go|go to|switch to|search|search for|look up|find|type|write|click|click on|"
                  r"double click|press|show|show me|tell me|send|select|create|make)(?: (?:the|my|an|to))*$", re.I)
# Ends in a word that always has something after it.
DANGLING = re.compile(r"\b(?:the|my|your|an|and|then|or|of|to|into|from|for|with|then go|and go|and open)$", re.I)
STOP_WORDS = ("stop listening", "stop online voice", "stop voice control", "স্টপ", "থামো", "শোনা বন্ধ করো")


def unfinished(text):
    """"bare" when a request stops before saying what, "cut" when its last word needs another one, else ""."""
    words = " ".join(text.strip(" .,!?…-।").split())
    if BARE.search(words):
        return "bare"
    return "cut" if DANGLING.search(words) else ""


def control(text):
    words = " ".join(text.lower().strip(" .!?।").split())
    if words in STOP_WORDS or command(text) in ("pause", "stop"):
        return "stop"
    # Whisper often mishears a lone "cancel". Cancelling is always safe.
    if words in ("cancell", "canceled", "cancelled", "console", "council", "cancer", "kansel"):
        return "cancel"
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
    if speech_models.invented(text):        # online speech too
        return "ignore"
    if re.fullmatch(r"(?:hello|hi|ok|okay|all ?right|alright then|right|hmm+|thanks?|thank you(?: for watching)?|confirm|yes|no)", words):
        return "ignore"
    if re.match(r"^(?:(?:hey )?(?:open ?)?sky[, ]+)?(?:please )?(?:do not|don['’]t|never)\b", words):
        return "ignore"
    return "task"


class ContinuousVoice:
    def __init__(self, device, mode, emit, unlocked, selected_model=""):
        self.device, self.mode, self.emit, self.unlocked = device, mode, emit, unlocked
        self.selected_model = selected_model
        self.stop = threading.Event()
        self.finish = threading.Event()
        self.clips = queue.Queue(maxsize=5)
        self.captions = queue.Queue(maxsize=1)
        self.source = None
        self.interrupt_at = 0
        self.recording = False       # someone is speaking right now; set by the capture thread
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
                                      lambda: self.emit("uploaded", None), self.selected_model)
        with asyncio.Runner() as loop:
            try:
                self.process_clips(loop, connection)
            finally:
                loop.run(connection.close())

    def give_up(self, stamp, text, kind):
        """Nobody finished the sentence. Asking the planner what "Open" means took five seconds."""
        if stamp < max(self.discard_before, self.interrupt_at):
            return
        if kind == "bare":
            self.emit("waiting", f"I heard only “{text.strip(' .!?…')}”. Please say the whole request.")
        else:
            self.emit("instruction", (stamp, text))

    def process_clips(self, loop, connection):
        half = None          # (stamp, sound, text, kind, since): a sentence the speaker paused in
        while not self.stop.is_set():
            try:
                stamp, pcm = self.clips.get(timeout=.1)
            except queue.Empty:
                if half and not self.recording and time.monotonic() - half[4] > HOLD:
                    self.give_up(half[0], half[2], half[3])
                    half = None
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
                before, half = half, None
                if before and (before[0] < max(self.discard_before, self.interrupt_at)
                               or len(before[1]) + len(pcm) > LIMIT):
                    before = None
                if before:
                    # Recognized again as one sentence: the halves alone are often misheard.
                    pcm = before[1] + pcm
                text = loop.run(transcribe(pcm, self.mode, SimpleNamespace(is_set=cancelled),
                                           commands=True, connection=connection))
                if cancelled():
                    continue
                self.check()
                if connection.transcript and control(connection.transcript) in ("ignore", "cancel", "stop"):
                    # A translation must not turn an explicit negation into a task.
                    text = connection.transcript
                if before and text:
                    late = re.search(r"\b(cancel|stop listening|never mind)\W*$", text, re.I)
                    text = late[1] if late else text
                kind = unfinished(text) if text else ""
                if kind and control(text) == "task":
                    half = (stamp, pcm, text, kind, time.monotonic())
                    self.emit("transcript", (stamp, connection.transcript or text, text.rstrip(" .") + "…"))
                    self.emit("waiting", "Go on…")
                    continue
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

    def caption(self):
        """Words while the person still speaks. On-device models only: nothing extra is sent."""
        transcriber = None
        while not self.stop.is_set():
            try:
                stamp, pcm = self.captions.get(timeout=.2)
            except queue.Empty:
                continue
            try:
                transcriber = transcriber or speech_models.LocalTranscriber(speech_models.effective(self.selected_model))
                text, _ = transcriber.transcribe(pcm, hint=HINT)
            except Exception:
                return           # the final transcription reports what is wrong
            if text and not self.stop.is_set() and stamp >= max(self.discard_before, self.interrupt_at):
                self.emit("partial", text)

    def look(self, stamp, pcm):
        """Queue the newest audio for the live caption, dropping an older unread one."""
        try:
            self.captions.get_nowait()
        except queue.Empty:
            pass
        try:
            self.captions.put_nowait((stamp, pcm))
        except queue.Full:
            pass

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
        pending, pcm = bytearray(), bytearray()
        gate = SpeechGate()
        frames = 0
        meter_at = check_at = 0
        overflow = False
        early = None         # the clip as it was when the speaker paused, already being recognized
        live = speech_models.is_local(speech_models.effective(self.selected_model))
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
                    if not gate.feed(frame):
                        # Keep just the onset and a short lead-in while idle.
                        del pcm[:-12288]
                        if self.finish.is_set():
                            self.finish.clear()
                            self.emit("notice", "No clear speech yet. Try again.")
                        continue
                    frames += 1
                    if frames == 1:
                        started = now - .128
                        self.recording = True
                        self.emit("hearing", True)
                    if len(pcm) > LIMIT:
                        pcm.clear()
                        overflow = True
                    finish = self.finish.is_set()
                    if finish:
                        self.finish.clear()
                    if gate.quiet == 0:
                        early = None
                    if live and not overflow:
                        if gate.quiet == EARLY_FRAMES:
                            early = bytes(pcm)
                            self.look(started, early)
                        elif gate.quiet == 0 and frames % LIVE_FRAMES == 0:
                            self.look(started, bytes(pcm))
                    if gate.quiet < END_FRAMES and not finish:
                        continue
                    self.emit("hearing", False)
                    if overflow:
                        self.emit("notice", "Long speech skipped. Keep each command under 18 seconds.")
                    else:
                        try:
                            self.clips.put_nowait((started, early or bytes(pcm)))
                        except queue.Full:
                            self.emit("notice", "Speech queue full. Please repeat your last command.")
                    self.recording = False
                    pcm.clear()
                    early = None
                    gate.reset()
                    frames = 0
                    overflow = False

    def run(self):
        message = "Voice control stopped. Microphone off."
        worker = threading.Thread(target=self.consume, name="opensky-transcribe")
        try:
            self.source = check_device(self.device)
            self.check()
            worker.start()
            if speech_models.is_local(speech_models.effective(self.selected_model)):
                threading.Thread(target=self.caption, name="opensky-caption", daemon=True).start()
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
