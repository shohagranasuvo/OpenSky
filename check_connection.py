"""One-shot local check. Request approval, read frame dimensions, then close without input."""
from pathlib import Path
import sys
import threading
sys.path.insert(0, str(Path(__file__).resolve().parent))
from portal import GLib, Session

def check():
    GLib.set_application_name("Ubuntu Desktop for Codex – Connection Check")
    GLib.set_prgname("ubuntu-desktop-mcp")
    loop = GLib.MainLoop()
    threading.Thread(target=loop.run, daemon=True).start()
    session = Session()
    try:
        print("Waiting for Ubuntu sharing approval. No mouse/key events or image export.", flush=True)
        session.start()
        print("The portal granted both input devices. Video frame size", session.native,
              "Logical monitor size", session.logical, flush=True)
    finally:
        session.close()
        loop.quit()
        print("Connection check closed.", flush=True)

if __name__ == "__main__":
    try:
        check()
    except (OSError, ValueError, RuntimeError, GLib.Error) as err:
        sys.exit(str(err))
