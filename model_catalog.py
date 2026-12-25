"""List models from the online provider selected in OpenSky."""
import json
import os
import selectors
import shutil
import subprocess
import sys
import time


def rows(data, key="data"):
    items = data.get(key, []) if isinstance(data, dict) else []
    names = []
    for item in items:
        if not isinstance(item, dict):
            continue
        model = item.get("id") or item.get("name")
        if isinstance(model, str):
            model = model.removeprefix("models/").strip()
            if model and model not in names:
                names.append(model)
    return sorted(names, key=str.casefold)


def codex_models(capability="all"):
    binary = shutil.which("codex")
    if not binary:
        raise RuntimeError("Install and sign in to Codex to list ChatGPT models.")
    proc = subprocess.Popen(
        [binary, "app-server", "--listen", "stdio://", "-c", 'model_provider="openai"'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={k: v for k, v in os.environ.items() if k not in ("OPENAI_BASE_URL", "RUST_LOG")},
    )
    try:
        proc.stdin.write((json.dumps({"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "opensky", "title": "OpenSky", "version": "1"},
            "capabilities": {"experimentalApi": True}}}) + "\n").encode())
        proc.stdin.flush()
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)

            def read_message():
                if not selector.select(20):
                    raise RuntimeError("Codex model list timed out.")
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("Codex model list unavailable. Check sign-in.")
                return json.loads(line)

            while read_message().get("id") != 1:
                pass
            proc.stdin.write(b'{"method":"initialized","params":{}}\n')
            proc.stdin.write(b'{"id":2,"method":"model/list","params":{"limit":100}}\n')
            proc.stdin.flush()
            while True:
                reply = read_message()
                if reply.get("id") == 2:
                    models = reply.get("result", {}).get("data", [])
                    selected = []
                    for model in models:
                        if not isinstance(model, dict) or not isinstance(model.get("model"), str):
                            continue
                        modalities = model.get("inputModalities", [])
                        if capability == "audio" and "audio" not in modalities:
                            continue
                        if capability == "drive" and "image" not in modalities:
                            continue
                        selected.append(model["model"])
                    return sorted(set(selected), key=str.casefold)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def list_models(vendor, capability="all"):
    if vendor == "chatgpt":
        return codex_models(capability)
    import httpx
    from freefall.config import Config

    cfg = Config()
    base = cfg.base_url(vendor)
    key = cfg.api_key(vendor)
    headers = {"accept": "application/json", "user-agent": "OpenSky/1"}
    url = base.rstrip("/") + "/models"
    params = None
    if vendor == "anthropic":
        if not key:
            raise RuntimeError("Set ANTHROPIC_API_KEY to list Anthropic models.")
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    elif vendor == "gemini":
        if not key:
            raise RuntimeError("Set GEMINI_API_KEY or GOOGLE_API_KEY to list Gemini models.")
        headers["x-goog-api-key"] = key
        params = {"pageSize": 1000}
    elif key:
        headers["authorization"] = "Bearer " + key
    if vendor == "ollama":
        url = base.removesuffix("/v1") + "/api/tags"
    with httpx.Client(timeout=12, follow_redirects=False, trust_env=False) as client:
        response = client.get(url, headers=headers, params=params)
        response.raise_for_status()
        data = response.json()
    names = rows(data, "models" if vendor in ("gemini", "ollama") else "data")
    if not names:
        raise RuntimeError("The provider returned no models.")
    return names


if __name__ == "__main__":
    try:
        print(json.dumps(list_models(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "all")))
    except Exception as exc:
        print(json.dumps({"error": str(exc)[:240]}))
        sys.exit(1)
