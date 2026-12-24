"""Install pinned local English speech models into this checkout, outside Git."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile
import shutil

ROOT = Path(__file__).resolve().parent / "models"
NAME = "vosk-model-small-en-us-0.15"
URL = f"https://alphacephei.com/vosk/models/{NAME}.zip"
DIGEST = "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"


VAD = ROOT / "silero_vad.onnx"
VAD_URL = "https://raw.githubusercontent.com/snakers4/silero-vad/v6.2.1/src/silero_vad/data/silero_vad.onnx"
VAD_SHA = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
WHISPER = ROOT / "ggml-base.en.bin"
WHISPER_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin"
WHISPER_SHA = "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"


def verify(path, expected):
    digest = sha256()
    with path.open("rb") as data:
        for block in iter(lambda: data.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise SystemExit(f"Integrity check failed for {path.name}. Check the file and run setup again.")


def fetch(path, url, expected):
    if path.exists():
        verify(path, expected)
        return
    print(f"Downloading {path.name}…", flush=True)
    with TemporaryDirectory(dir=ROOT) as tmp:
        part = Path(tmp) / path.name
        with urlopen(url, timeout=90) as response, part.open("wb") as output:
            shutil.copyfileobj(response, output)
        verify(part, expected)
        part.rename(path)


def install():
    ROOT.mkdir(exist_ok=True)
    fetch(VAD, VAD_URL, VAD_SHA)
    fetch(WHISPER, WHISPER_URL, WHISPER_SHA)
    target = ROOT / NAME
    if (target / "am/final.mdl").is_file():
        return
    if target.exists():
        raise SystemExit(f"Incomplete model at {target}. Move it aside and rerun setup.")
    with TemporaryDirectory(dir=ROOT) as tmp:
        archive = Path(tmp) / "model.zip"
        print("Downloading the English offline speech model (40 MiB)…", flush=True)
        with urlopen(URL, timeout=60) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
        verify(archive, DIGEST)
        with ZipFile(archive) as model:
            model.extractall(tmp)
        (Path(tmp) / NAME).rename(target)


if __name__ == "__main__":
    install()
