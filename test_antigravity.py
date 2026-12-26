"""Antigravity as the planner and the thinking levels, with a stand-in `agy` in a throwaway home."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import antigravity
import background
import connections
import fastdrive


class Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        env = patch.dict(os.environ, {"HOME": folder.name, "PATH": f"{folder.name}/bin:/usr/bin:/bin", "CODEX_HOME": folder.name,
                                      "XDG_STATE_HOME": folder.name + "/state", "GEMINI_API_KEY": "never-passed-on"})
        env.start()
        os.environ.pop("OPENSKY_AGY", None)
        self.addCleanup(env.stop)
        (self.home / "bin").mkdir()
        shutil.copy(Path(__file__).with_name("bench") / "fake_agy.py", self.home / "bin/agy")
        self.addCleanup(setattr, connections.Antigravity, "models", {})

    def calls(self):
        return [json.loads(line) for line in (self.home / "agy-calls").read_text().splitlines()]


class Task(Home):
    def run_task(self, words):
        brain = self.home / ".gemini/antigravity-cli/brain"
        for name in ("11111111-2222-3333-4444-555555555555", "99999999-2222-3333-4444-555555555555"):
            (brain / name).mkdir(parents=True)
            (brain / name / "media_0.jpg").write_text("a screen")
        fastdrive.save_settings(provider="antigravity:gemini-helium", effort="high")
        said = []
        job = antigravity.AntigravityJob(words, lambda kind, value: said.append((kind, value)))
        with tempfile.TemporaryDirectory() as tmp, patch.object(antigravity, "ROOT", self.home):
            (self.home / "OpenSky").write_text(f'#!/bin/sh\nexec {sys.executable} {self.home}/tools.py\n')
            (self.home / "OpenSky").chmod(0o755)
            (self.home / "tools.py").write_text('''import json, sys
for line in sys.stdin:
    ask = json.loads(line)
    if "id" in ask:
        print(json.dumps({"jsonrpc": "2.0", "id": ask["id"], "result": {"content": [{"type": "text", "text": "ok"}]}}), flush=True)
''')
            job.execute(Path(tmp))
        return job, said

    def test_a_task_is_locked_down_and_its_record_deleted(self):
        job, said = self.run_task("scroll down")
        self.assertEqual((job.completed, job.error), (True, ""))
        self.assertIn("desktop_key: text", job.result)
        self.assertIn(("action", ("started", "desktop_key", {"key": "Page_Down", "show_result": True})), said)
        saw = json.loads((self.home / "agy-task").read_text())
        rules = saw["settings"]["permissions"]
        for kind in ("command", "unsandboxed", "write_file", "read_url", "execute_url", "download_url"):
            self.assertIn(kind + "(*)", rules["deny"])
        self.assertTrue(all(rule.startswith(("mcp(ubuntu_desktop/", "read_file(" + str(self.home / ".gemini"))) for rule in rules["allow"]))
        self.assertEqual(saw["keys"], [])
        self.assertTrue(saw["prompt"].endswith("User request: scroll down"))
        run = next(c for c in self.calls() if "--input-format" in c)
        self.assertEqual((run[run.index("--model") + 1], run[run.index("--effort") + 1]), ("gemini-helium", "high"))
        self.assertNotIn("scroll down", " ".join(run))       # other users could read it in the process list
        end = time.monotonic() + 5
        while ["conversations", "clean", "--yes", "11111111-2222-3333-4444-555555555555"] not in self.calls():
            self.assertLess(time.monotonic(), end)
            time.sleep(.05)
        while len(left := os.listdir(self.home / ".gemini/antigravity-cli/brain")) > 1 and time.monotonic() < end:
            time.sleep(.05)
        self.assertEqual(left, ["99999999-2222-3333-4444-555555555555"])     # the user's own conversations stay

    def test_a_used_up_limit_is_explained(self):
        job, said = self.run_task("limit")
        self.assertFalse(job.completed)
        self.assertIn("limit", job.error)
        self.assertIn(("progress", "Antigravity is busy. Trying again"), said)

    def test_the_fast_engine_never_gets_it(self):
        fastdrive.save_settings(provider="antigravity:gemini-helium")
        with patch.object(fastdrive.BRAIN, "available", return_value=True):
            self.assertFalse(fastdrive.fast())
            with self.assertRaises(RuntimeError):
                fastdrive.BRAIN.ensure("antigravity:gemini-helium")
            fastdrive.save_settings(provider="")
            self.assertTrue(fastdrive.fast())


class Account(Home):
    def test_states(self):
        state, _words, person, models = antigravity.look()
        self.assertEqual((state, person), ("in", "maya@example.com"))
        self.assertEqual(models, {"gemini-helium": ("Gemini Helium", ("low", "medium", "high", "xhigh")), "gemini-plain": ("Gemini Plain", ())})
        (self.home / "agy-signed-out").touch()
        self.assertEqual(antigravity.look()[0], "out")
        (self.home / "bin/agy").unlink()
        self.assertEqual(antigravity.look()[0], "missing")


class Thinking(Home):
    def test_levels_follow_the_model(self):
        (self.home / "models_cache.json").write_text(json.dumps({"models": [
            {"slug": "gpt-a", "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high", "xhigh", "max", "ultra")]},
            {"slug": "gpt-b", "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium")]}]}))
        self.assertEqual(fastdrive.efforts("chatgpt:gpt-a"), ("low", "medium", "high", "xhigh", "max"))
        self.assertEqual(fastdrive.effort("chatgpt:gpt-a"), "low")
        self.assertEqual(fastdrive.effort("openai-compatible:x"), "")
        fastdrive.save_settings(effort="xhigh")
        self.assertEqual(fastdrive.effort("chatgpt:gpt-a"), "xhigh")
        self.assertEqual(fastdrive.effort("chatgpt:gpt-b"), "medium")
        self.assertEqual(fastdrive.effort("openai-compatible:x"), "high")
        self.assertEqual(fastdrive.effort("anthropic:x"), "")
        with self.assertRaises(ValueError):
            fastdrive.save_settings(effort="ultra")

    def test_the_classic_engine_is_told(self):
        with patch.object(background.shutil, "which", return_value="/usr/bin/codex"):
            self.assertIn('model_reasoning_effort="high"', background.command(self.home, "gpt-a", "high"))
            self.assertNotIn("model_reasoning_effort", " ".join(background.command(self.home, "gpt-a")))


if __name__ == "__main__":
    unittest.main()
