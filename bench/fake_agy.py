#!/usr/bin/env python3
"""Stands in for Google's `agy`: a made-up account, and one task that looks at the screen and presses a key."""
import json
import os
import subprocess
import sys
from pathlib import Path

args, home = sys.argv[1:], Path(os.environ["HOME"])
signed_out = home / "agy-signed-out"
with (home / "agy-calls").open("a") as calls:
    calls.write(json.dumps(args) + "\n")


def tell(kind, **data):
    print(json.dumps({"event": kind, "conversation_id": "11111111-2222-3333-4444-555555555555", kind: data}), flush=True)


if args[:2] == ["login", "--status"]:
    print("Not signed in." if signed_out.exists() else "Signed in as maya@example.com (Google OAuth).")
    sys.exit(signed_out.exists())
elif args == ["login"]:
    signed_out.unlink(missing_ok=True)
elif args == ["logout"]:
    signed_out.touch()
elif args == ["models"]:
    print("Fetching available models...")
    for level in ("High", "XHigh", "Medium", "Low"):
        print(f"gemini-helium-{level.lower()}\tGemini Helium ({level})")
    print("gemini-plain\tGemini Plain")
elif "--input-format" in args:
    text = json.loads(sys.stdin.readline())["message"]["content"]
    (home / "agy-task").write_text(json.dumps({"prompt": text, "settings": json.loads(Path(args[args.index("--settings") + 1]).read_text()),
                                               "folder": os.getcwd(), "keys": [k for k in os.environ if k.endswith("_API_KEY")]}))
    tell("init", tools=[])
    if "limit" in text.rsplit("User request:", 1)[1]:
        tell("step_update", step_type="error_message", state="DONE")
        tell("result", status="ERROR", response="")
        sys.exit()
    config = json.loads(Path(".agents/mcp_config.json").read_text())["mcpServers"]["ubuntu_desktop"]
    server = subprocess.Popen([config["command"], *config["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              env={**os.environ, **config["env"]}, cwd=config["cwd"])
    count = 0

    def call(method, params):
        global count
        count += 1
        server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": count, "method": method, "params": params}) + "\n")
        server.stdin.flush()
        while True:
            answer = json.loads(server.stdout.readline())
            if answer.get("id") == count:
                return answer
    call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "fake", "version": "1"}})
    server.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
    said = []
    for tool, parameters in (("desktop_observe", {"include_image": True}), ("desktop_key", {"key": "Page_Down", "show_result": True})):
        info = {"name": "mcp_ubuntu_desktop_" + tool, "parameters": parameters}
        tell("step_update", step_type="tool", state="ACTIVE", tool_name=info["name"], tool_info=info)
        result = call("tools/call", {"name": tool, "arguments": parameters}).get("result") or {"isError": True}
        said.append(f"{tool}: {'failed' if result.get('isError') else ' '.join(c['type'] for c in result['content'])}")
        tell("step_update", step_type="tool", state="ERROR" if result.get("isError") else "DONE", tool_name=info["name"], tool_info=info)
    server.terminate()
    tell("step_update", step_type="agent_response", state="DONE")
    tell("result", status="SUCCESS", response="Done. " + "; ".join(said))
