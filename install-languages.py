"""Optional local multilingual dictation model. No audio is captured here."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from setup_voice import ROOT, fetch

if __name__ == "__main__":
    ROOT.mkdir(exist_ok=True)
    fetch(ROOT / "ggml-base.bin",
          "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin",
          "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe")
    print("Multilingual dictation installed.")
