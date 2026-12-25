"""Model labels come from local metadata or live responses. Never query a provider for UI."""
import json
import os
from pathlib import Path
import re
import tempfile

import permissions


def valid_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", value) else ""


def local_models(folder=None):
    """Read only public model IDs and modality flags from the CLI's local cache."""
    folder = folder or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        models = json.loads((folder / "models_cache.json").read_bytes())["models"]
        visible = [m for m in models if m.get("visibility") == "list" and valid_id(m.get("slug"))]
        visible.sort(key=lambda m: m.get("priority", 100))
        audio = next((m["slug"] for m in visible if "audio" in m.get("input_modalities", [])), "")
        images = [m["slug"] for m in visible if "image" in m.get("input_modalities", [])]
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return "", ""
    # Use an explicit compatible user selection only. Preserve the CLI default if unknown.
    try:
        with (folder / "config.toml").open() as source:
            for line in source:
                if line.lstrip().startswith("["):
                    break
                match = re.fullmatch(r"""\s*model\s*=\s*["']([\w.-]+)["']\s*(?:#.*)?""", line.strip())
                if match:
                    return audio, match[1] if match[1] in images else ""
    except (OSError, UnicodeError):
        pass
    return audio, ""


AUDIO_MODEL, DRIVE_MODEL = local_models()


KINDS = ("voice", "drive", "voice_language")
LANGUAGES = ("", "en", "bn")


def selected_model(kind, default=""):
    if kind not in KINDS:
        raise ValueError("Unknown model preference.")
    try:
        data = json.loads((permissions.root() / "model-selection.json").read_text())
        value = data.get(kind, "")
    except (OSError, ValueError, TypeError, AttributeError):
        value = ""
    return valid_id(value) or default


def save_model(kind, value):
    if kind not in KINDS or (value and not valid_id(value)) or (kind == "voice_language" and value not in LANGUAGES):
        raise ValueError("Choose a valid model ID.")
    folder = permissions.private_dir(permissions.root())
    path = folder / "model-selection.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        data = {}
    data[kind] = value
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as out:
        out.write(json.dumps(data, sort_keys=True))
        out.flush()
        os.fsync(out.fileno())
        os.fchmod(out.fileno(), 0o600)
    os.replace(out.name, path)


def model_name(model):
    import speech_models
    if model in speech_models.BY_ID:
        return speech_models.BY_ID[model].label + " (on device)"
    if not model:
        return "Auto"
    if model.startswith("gpt-"):
        return "GPT-" + model[4:].title()
    return model
