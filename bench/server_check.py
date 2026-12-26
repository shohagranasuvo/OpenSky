"""A Drive task planned by "your own server": the real planner and input, a scripted model server.

    bench/isolated.sh bench/server_check.py
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "bench"), str(ROOT)]
import nested  # noqa: E402
import run_drive  # noqa: E402
from fake_server import KEY, FakeServer  # noqa: E402

out = ROOT / "bench/results/server"
out.mkdir(parents=True, exist_ok=True)


def main():
    import fastdrive  # the engine lives in the real data folder, not the throwaway one
    fastdrive.BRAIN = fastdrive.Brain(Path.home() / ".local/share/opensky-engines/freefall-v0.3.1")
    server = FakeServer(['type "Ocean 42"', 'done "Typed it."'])
    shell = nested.Shell(out / "shell.log")
    results = []

    def check(name, ok, detail=""):
        results.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if not ok else ""), flush=True)
    try:
        fastdrive.saved_keys = lambda timeout=0: {"OPENAI_COMPATIBLE_API_KEY": KEY, "OPENAI_API_KEY": "other-key"}
        fastdrive.save_settings(server=server.address + "/v1", provider="openai-compatible:sees")
        args = argparse.Namespace(engine="fast", planner="openai-compatible:sees", verbose=False, timeout=90, model="", effort="")
        result = run_drive.run_case("type", run_drive.CASES["type"], shell, out, args)
        check("the task is done on screen", result.get("ok") or result.get("passed"), result)
        check("the server got screenshots", server.pictures >= 1, server.pictures)
        check("with its own key only", server.keys and set(server.keys) == {"Bearer " + KEY}, set(server.keys))
        fastdrive.BRAIN.ensure("ollama:any")
        words = Path(f"/proc/{fastdrive.BRAIN.proc.pid}/environ").read_bytes().decode()
        check("another planner never gets that key", KEY not in words)
    finally:
        fastdrive.BRAIN.close()
        shell.close()
        server.close()
    print(f"SUMMARY {sum(results)}/{len(results)} passed -> {out}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
