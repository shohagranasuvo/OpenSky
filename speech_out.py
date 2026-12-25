"""Spoken replies through Ubuntu's speech-dispatcher. Local only, off by default.

The text goes to `spd-say` on stdin (pipe mode), so a reply can never be read as an option,
and nothing is sent over the network by OpenSky.
"""
import re
import shutil
import subprocess
from contextlib import suppress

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


def say(text, language=""):
    """Speak one reply, replacing whatever is being spoken. Returns False when it cannot."""
    text = speakable(text)
    if not text or not available():
        return False
    stop()
    if not language and re.search("[\u0980-\u09FF]", text):
        language = "bn"  # Bangla replies get a Bangla voice
    command = ["spd-say", "-e", "-N", "OpenSky", "-P", "message"]
    if re.fullmatch(r"[a-z]{2}(-[A-Za-z]{2})?", language or ""):
        command += ["-l", language]
    try:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        proc.stdin.write(text.encode())
        proc.stdin.close()
    except OSError:
        return False
    return True


def stop():
    if available():
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["spd-say", "-C"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=2, check=False)
