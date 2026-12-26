"""Spoken replies through Ubuntu's speech-dispatcher. Local only, off by default.

The text goes to `spd-say` on stdin (pipe mode), so a reply can never be read as an option,
and nothing is sent over the network by OpenSky.
"""
from array import array
from contextlib import suppress
import re
import shutil
import subprocess
import threading

LIMIT = 400  # a reply is spoken, a report is not: long answers are cut at a sentence


def available():
    return shutil.which("spd-say") is not None


def speakable(text):
    """Plain sentences: no markdown, links or code, at most LIMIT characters."""
    text = re.sub(r"```.*?```", " ", str(text or ""), flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[`*_#>|]+", " ", text)
    text = " ".join(text.split())
    if len(text) > LIMIT:
        cut = max(text.rfind(mark, 0, LIMIT) for mark in (". ", "! ", "? "))
        text = text[:cut + 1] if cut > LIMIT // 3 else text[:LIMIT].rsplit(" ", 1)[0] + "…"
    return text


def watch(proc, on_level):
    """Report how loud the speakers are (0..1) until the reply has been spoken, then None.
    Reads the output's own monitor, in memory only, and only while OpenSky itself speaks."""
    meter = None
    if shutil.which("parec"):
        with suppress(OSError):
            meter = subprocess.Popen(["parec", "-d", "@DEFAULT_MONITOR@", "--format=s16le", "--rate=8000",
                                      "--channels=1", "--latency-msec=30"], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def read():
        while chunk := meter.stdout.read(800):  # 50 ms
            samples = array("h", chunk[:len(chunk) // 2 * 2])
            on_level(min(1.0, max(map(abs, samples), default=0) / 20000))

    def wait():
        with suppress(subprocess.TimeoutExpired):
            proc.wait(120)
        if meter:
            meter.terminate()
            meter.wait()
        on_level(None)
    on_level(0.0)
    if meter:
        threading.Thread(target=read, daemon=True, name="opensky-speech-level").start()
    threading.Thread(target=wait, daemon=True, name="opensky-speech-end").start()


def say(text, language="", on_level=None):
    """Speak one reply, replacing whatever is being spoken. Returns False when it cannot.
    `on_level` gets the loudness while it speaks and None at the end, from other threads."""
    text = speakable(text)
    if not text or not available():
        return False
    stop()
    if not language and re.search("[\u0980-\u09FF]", text):
        language = "bn"  # Bangla replies get a Bangla voice
    command = ["spd-say", "-e", "-N", "OpenSky", "-P", "message"]
    if on_level:
        command.append("-w")  # stay until it has been spoken
    if re.fullmatch(r"[a-z]{2}(-[A-Za-z]{2})?", language or ""):
        command += ["-l", language]
    try:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        proc.stdin.write(text.encode())
        proc.stdin.close()
    except OSError:
        return False
    if on_level:
        watch(proc, on_level)
    return True


def stop():
    if available():
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["spd-say", "-C"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=2, check=False)
