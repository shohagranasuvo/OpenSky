"""Every voice model OpenSky can use: on-device Whisper (whisper.cpp) and online audio models.

On-device models run on the CPU through pywhispercpp. Audio never leaves the
computer. Downloads are pinned to one upstream revision and checked by SHA-256.
Model IDs use only [A-Za-z0-9._-] so they pass model_info.valid_id.
"""
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import tempfile
import threading
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent / "models"
REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"
BASE_URL = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{REVISION}/"
PREFIX = "local-"


@dataclass(frozen=True)
class LocalModel:
    id: str
    label: str
    file: str
    sha: str
    size: int
    multilingual: bool
    note: str


LOCAL = (
    LocalModel("local-whisper-base-en", "Whisper Base English", "ggml-base.en.bin",
               "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002", 147964211,
               False, "Fastest. English only."),
    LocalModel("local-whisper-base", "Whisper Base", "ggml-base.bin",
               "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe", 147951465,
               True, "Fast. Bangla and English, lower accuracy."),
    LocalModel("local-whisper-small", "Whisper Small", "ggml-small-q5_1.bin",
               "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb", 190085487,
               True, "Balanced. Bangla and English."),
    LocalModel("local-whisper-medium", "Whisper Medium", "ggml-medium-q5_0.bin",
               "19fea4b380c3a618ec4723c3eef2eb785ffba0d0538cf43f8f235e7b3b34220f", 539212467,
               True, "More accurate, slower."),
    LocalModel("local-whisper-turbo", "Whisper Large v3 Turbo", "ggml-large-v3-turbo-q5_0.bin",
               "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2", 574041195,
               True, "Most accurate for Bangla. Slowest."),
)
BY_ID = {m.id: m for m in LOCAL}
BANGLA = re.compile(r"[ঀ-৿]")


def is_local(model_id):
    return isinstance(model_id, str) and model_id in BY_ID


def path(model):
    return ROOT / model.file


def installed(model):
    file = path(model)
    return file.is_file() and file.stat().st_size == model.size


def best_installed():
    """English speech: the fastest English model. Bangla or mixed: the balanced multilingual one."""
    from model_info import selected_model
    if selected_model("voice_language", "") == "en":
        order = ("local-whisper-base-en", "local-whisper-base", "local-whisper-small",
                 "local-whisper-medium", "local-whisper-turbo")
    else:
        order = ("local-whisper-small", "local-whisper-base", "local-whisper-medium",
                 "local-whisper-turbo", "local-whisper-base-en")
    return next((i for i in order if installed(BY_ID[i])), "")


def effective(selected):
    """The voice model to use: the user's choice. Automatic: the on-device English model when
    the language is English (0.3 s a phrase against 3 s online, and audio stays here), else
    online audio when the account has it, else the best downloaded model."""
    if selected:
        return selected
    from model_info import selected_model
    if selected_model("voice_language", "") == "en" and installed(BY_ID["local-whisper-base-en"]):
        return "local-whisper-base-en"
    from model_info import AUDIO_MODEL
    return "" if AUDIO_MODEL else best_installed()


def size_label(size):
    return f"{size / 1048576:.0f} MB"


def catalog(online=()):
    """Rows for the voice model picker: (id, title, detail, ready)."""
    rows = []
    for m in LOCAL:
        ready = installed(m)
        rows.append((m.id, m.label + ("" if ready else f"  (download {size_label(m.size)})"),
                     m.note, ready))
    for name in online:
        rows.append((name, name + "  (online)", "Online speech. Audio goes to OpenAI.", True))
    return rows


def verify(file, expected):
    digest = sha256()
    with file.open("rb") as data:
        for block in iter(lambda: data.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest() == expected


def install(model_id, progress=lambda done, total: None, cancelled=lambda: False):
    model = BY_ID[model_id]
    target = path(model)
    if installed(model):
        return target
    ROOT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".download-") as tmp:
        part = Path(tmp) / model.file
        with urlopen(BASE_URL + model.file, timeout=60) as response, part.open("wb") as out:
            done = 0
            while block := response.read(1 << 20):
                if cancelled():
                    raise RuntimeError("Download cancelled.")
                out.write(block)
                done += len(block)
                progress(done, model.size)
        if part.stat().st_size != model.size or not verify(part, model.sha):
            raise RuntimeError(f"Integrity check failed for {model.file}. Nothing was installed.")
        part.rename(target)
    return target


# Whisper invents these for silence, music and noise.
HALLUCINATION = re.compile(
    r"^\W*(?:thank(?:s| you)(?: (?:so much|very much))?(?: for watching)?|you|bye|"
    r"\[[^\]]*\]|\([^)]*\)|♪+|music|subtitles? by .*|please subscribe.*|ধন্যবাদ)\W*$", re.I)


# Lines from video subtitles that Whisper learned by heart and "hears" in noise or unclear speech, often
# with 90% confidence. Dropped whatever the confidence: the first one opened a shop nobody had asked for.
SUBTITLES = re.compile(
    r"beadaholique|\bwww\.com\b|"
    r"^\W*(?:(?:please |and )*(?:click|check out|see) (?:on )?the links? (?:in|below|to)\b.*(?:description|below|video).*|"
    r"(?:please |and |don['’]t forget to |like and )*subscribe\b.*(?:channel|videos?|updates?|bell).*|"
    r"(?:go to|visit) (?:the|our|my) (?:website|channel)|the bell\b.*|(?:the )?end|(?:beep(?:ing)?\W*)+|pf+t|[a-z]|"
    r"(?:the|and|or|be|so|uh+|um+|oh+|a+h+|hmm+)|(?:i'll )?see you (?:in the )?next (?:time|video).*)\W*$", re.I)
LOOP = re.compile(r"\b(\w+(?:\W+\w+){0,3}?)(?:\W+\1\b){4,}", re.I)     # "Click, click, click, click, click"


def invented(text):
    """True for words a speech model makes up when nobody said anything clear."""
    return bool(HALLUCINATION.match(text) or SUBTITLES.search(text) or LOOP.search(text))


SPELLING = {"chatgpt": "ChatGPT", "chatgbt": "ChatGPT", "linkedin": "LinkedIn", "youtube": "YouTube",
            "github": "GitHub", "whatsapp": "WhatsApp"}
NAMES = re.compile(r"\b(?:chat[ .,-]{0,2}g[pb]t|linked[ -]?in(?= (?:profile|jobs|feed|page)\b|[.!?]?$)|you[ -]tube|"
                   r"git[ -]hub|whats[ -]app)\b", re.I)


class LocalTranscriber:
    """One loaded whisper.cpp model, shared across clips and threads."""
    _cache = {}
    _lock = threading.Lock()
    _done = {}               # the last few results, so a clip recognized early is not run twice

    def __init__(self, model_id):
        self.model = BY_ID[model_id]
        if not installed(self.model):
            raise RuntimeError(f"{self.model.label} is not downloaded. Choose it under Voice model to download it.")

    def _load(self):
        from pywhispercpp.model import Model
        if self.model.id not in self._cache:
            self._cache.clear()  # keep a single model in memory
            self._cache[self.model.id] = Model(
                str(path(self.model)), redirect_whispercpp_logs_to=None,
                n_threads=max(2, min(8, os.cpu_count() or 2)), no_timestamps=True,
                print_progress=False, print_realtime=False)
        return self._cache[self.model.id]

    def warm(self):
        with self._lock:
            self._load()

    def transcribe(self, pcm, *, translate=False, language="", hint=""):
        """Return (text, language). pcm is 16 kHz mono int16. Language is 'bn', 'en' or ''."""
        import numpy as np
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
        if samples.size < 16000 * .3:
            return "", ""
        if samples.size < 16000:  # Whisper is unreliable below one second.
            samples = np.concatenate([samples, np.zeros(16000 - samples.size, np.float32)])
        if not language and self.model.multilingual:
            from model_info import selected_model
            language = selected_model("voice_language", "")
        # A fixed language skips Whisper's detection pass, which doubles the time.
        lang = language or ("auto" if self.model.multilingual else "en")
        key = (self.model.id, lang, bool(translate), hint, sha256(pcm).digest())
        with self._lock:
            if key in self._done:
                return self._done[key]
            segments = self._load().transcribe(
                samples, language=lang, audio_ctx=self.window(samples.size, lang), translate=bool(translate and self.model.multilingual),
                single_segment=True, no_context=True, suppress_nst=True, initial_prompt=hint)
        text = NAMES.sub(lambda m: SPELLING[re.sub(r"\W", "", m[0]).lower()],
                         " ".join(" ".join(s.text for s in segments).split()))
        detected = "bn" if BANGLA.search(text) else ("en" if text.isascii() and text else "")
        clear = text and not invented(text) and text.isprintable()
        result = (text[:500] if clear else "", detected)
        with self._lock:
            while len(self._done) >= 4:
                self._done.pop(next(iter(self._done)))
            self._done[key] = result
        return result

    def window(self, samples, language):
        """Encoder length in 20 ms steps. Whisper always encodes 30 s; a command is far shorter.
        Measured: 512 steps keep English accuracy at a third of the time. Other languages and
        larger models keep the full window (0)."""
        least = {"local-whisper-base-en": 512, "local-whisper-base": 512, "local-whisper-small": 768}.get(self.model.id)
        if not least or language != "en":
            return 0
        return min(1500, max(least, int(samples / 16000 * 50) + 64))
